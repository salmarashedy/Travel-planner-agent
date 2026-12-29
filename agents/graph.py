import operator
from collections.abc import Callable
from datetime import date
from typing import Annotated, TypedDict

from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import END, START, StateGraph

from agents.decide import Decision, decide
from agents.extract import StructuredLLM, extract
from agents.grounding import tidy_extraction
from agents.merge import MergeResult, merge
from agents.reply import FALLBACK, build_reply
from agents.side_answer import answer_side_question
from schemas.trip import Extraction, TripSpec


ACCOMMODATION = "accommodation_budget_amount"


class ChatState(TypedDict, total=False):
    messages: Annotated[list[dict], operator.add]
    user_id: str
    spec: dict
    awaiting_confirmation: bool
    confirmed: bool
    ask_counts: dict[str, int]
    reply: str
    # the field our last question was about, when a bare "800" could mean two things
    pending: str | None
    # what the traveller really saw, when the chat service replaced the reply
    shown_reply: str | None

    # per turn
    prev_spec: dict
    extraction: dict | None
    rejected: dict[str, str]
    conflicts: list[str]
    side_question: str | None
    side_answer: str | None
    action: str
    fields: list[str]


def _spec(state: ChatState, key: str = "spec") -> TripSpec:
    return TripSpec(**state.get(key, {}))


def _dump(spec: TripSpec) -> dict:
    return spec.model_dump(mode="json")


def _user_message(state: ChatState) -> str:
    return state["messages"][-1]["content"]


def _last_question(state: ChatState) -> str | None:
    if state.get("shown_reply"):
        return state["shown_reply"]
    for message in reversed(state["messages"][:-1]):
        if message["role"] == "assistant":
            return message["content"]
    return None


def _history(state: ChatState) -> list[dict]:
    earlier = state["messages"][:-1]
    if state.get("shown_reply") and earlier and earlier[-1]["role"] == "assistant":
        return [*earlier[:-1], {"role": "assistant", "content": state["shown_reply"]}]
    return earlier


def _next_pending(state: ChatState) -> str | None:
    """Which field a bare amount in the next message would answer."""
    if ACCOMMODATION in state["fields"] and "budget_amount" not in state["fields"]:
        return ACCOMMODATION
    if state["action"] in ("redirect", "clarify"):
        return state.get("pending")  # still waiting for the same answer
    return None


def build_graph(
    llm: StructuredLLM,
    checkpointer: BaseCheckpointSaver | None = None,
    today: Callable[[], date] = date.today,
):
    async def extract_node(state: ChatState) -> dict:
        spec = _spec(state)
        found = await extract(
            llm,
            _user_message(state),
            spec,
            today(),
            last_question=_last_question(state),
            history=_history(state),
        )
        if found is not None:
            found = tidy_extraction(found, _user_message(state), state.get("pending"))
        return {
            "spec": _dump(spec),
            "prev_spec": _dump(spec),
            "confirmed": state.get("confirmed", False),
            "extraction": found.model_dump(mode="json") if found else None,
            "rejected": {},
            "conflicts": [],
            "side_question": None,
            "side_answer": None,
            "fields": [],
            "shown_reply": None,
        }

    def fail_node(state: ChatState) -> dict:
        return {
            "action": "fail",
            "reply": FALLBACK,
            "messages": [{"role": "assistant", "content": FALLBACK}],
        }

    def merge_node(state: ChatState) -> dict:
        result = merge(
            _spec(state),
            Extraction(**state["extraction"]),
            _user_message(state),
            today(),
            pending=state.get("pending"),
        )
        return {
            "spec": _dump(result.spec),
            "rejected": result.rejected,
            "conflicts": result.conflicts,
            "side_question": result.side_question,
        }

    def decide_node(state: ChatState) -> dict:
        merged = MergeResult(spec=_spec(state), rejected=state["rejected"], conflicts=state["conflicts"])
        decision = decide(
            merged,
            _spec(state, "prev_spec"),
            Extraction(**state["extraction"]),
            state.get("awaiting_confirmation", False),
            today(),
            already_confirmed=state.get("confirmed", False),
        )
        return {
            "spec": _dump(decision.spec),
            "action": decision.action,
            "fields": decision.fields,
            "conflicts": decision.conflicts,
            "rejected": decision.rejected,
            "awaiting_confirmation": decision.awaiting_confirmation,
            "confirmed": decision.action == "confirmed",
        }

    async def side_answer_node(state: ChatState) -> dict:
        return {"side_answer": await answer_side_question(llm, state["side_question"])}

    def needs_side_answer(state: ChatState) -> str:
        if state.get("side_question") and state["action"] != "confirmed":
            return "side_answer"
        return "reply"

    def reply_node(state: ChatState) -> dict:
        extraction = Extraction(**state["extraction"])
        decision = Decision(
            action=state["action"],
            spec=_spec(state),
            fields=state["fields"],
            conflicts=state["conflicts"],
            rejected=state["rejected"],
            awaiting_confirmation=state["awaiting_confirmation"],
        )
        reply = build_reply(
            decision,
            _spec(state, "prev_spec"),
            extraction.message_type,
            state.get("ask_counts", {}),
            unclear=extraction.unclear,
            side_answer=state.get("side_answer"),
            user_message=_user_message(state),
            # asking a side question isn't ignoring ours, so don't count it
            count_asks=not state.get("side_question"),
        )
        return {
            "reply": reply.text,
            "ask_counts": reply.ask_counts,
            "pending": _next_pending(state),
            "messages": [{"role": "assistant", "content": reply.text}],
        }

    graph = StateGraph(ChatState)
    graph.add_node("extract", extract_node)
    graph.add_node("fail", fail_node)
    graph.add_node("merge", merge_node)
    graph.add_node("decide", decide_node)
    graph.add_node("side_answer", side_answer_node)
    graph.add_node("reply", reply_node)

    graph.add_edge(START, "extract")
    graph.add_conditional_edges(
        "extract", lambda s: "fail" if s["extraction"] is None else "merge", ["fail", "merge"]
    )
    graph.add_edge("merge", "decide")
    graph.add_conditional_edges("decide", needs_side_answer, ["side_answer", "reply"])
    graph.add_edge("side_answer", "reply")
    graph.add_edge("fail", END)
    graph.add_edge("reply", END)

    return graph.compile(checkpointer=checkpointer or InMemorySaver())


def _config(session_id: str) -> dict:
    return {"configurable": {"thread_id": session_id}}


async def run_turn(graph, session_id: str, message: str, user_id: str | None = None) -> ChatState:
    turn: ChatState = {"messages": [{"role": "user", "content": message}]}
    if user_id:
        turn["user_id"] = user_id
    # one save per turn is enough; the default saves after every step
    return await graph.ainvoke(turn, config=_config(session_id), durability="exit")


async def note_shown_reply(graph, session_id: str, reply: str, pending: str | None = None) -> None:
    """Record the reply the traveller saw, so the next message is read as its answer."""
    await graph.aupdate_state(
        _config(session_id), {"shown_reply": reply, "pending": pending}, as_node="reply"
    )
