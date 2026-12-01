# Travel Planner frontend

React, TypeScript, Vite, and Tailwind CSS.

## Run locally

From the repository root, set up and launch FastAPI in PowerShell:

```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
Copy-Item .env.example .env
ollama pull qwen3:4b-thinking-2507-q4_K_M
python -m uvicorn main:app --reload
```

Keep Ollama running. If you already have a backend `.env`, keep it. For live hotel searches, set `LITEAPI_KEY` in the same shell before starting FastAPI.

In a second terminal, from the repository root:

```powershell
cd frontend
npm.cmd ci
npm.cmd run dev
```

Open the Vite URL printed in the terminal (normally http://localhost:5173). Use a Node.js version supported by the locked Vite version, such as Node.js 24.

## API configuration

By default, the browser calls `/api/chat` on its own origin. The Vite development and preview proxy removes `/api` and forwards the request to FastAPI's `POST /chat` at `http://127.0.0.1:8000`.

Copy the frontend `.env.example` to `.env.local` to set `API_PROXY_TARGET` for a different FastAPI origin or `VITE_API_BASE_URL` for a different browser-visible base. For a deployed build, configure the hosting proxy to forward `/api/chat` to FastAPI `/chat`. An absolute, cross-origin API base requires CORS support from the backend.

## Build

```powershell
npm.cmd run build
```

The build checks TypeScript before Vite writes the production files to `dist/`.

## Current behavior

The browser keeps the active session ID and transcript in session storage. FastAPI keeps conversation state in memory. Start a new trip from the workspace if the backend has restarted and lost the session.

Use the planner to send a note or submit travel details. Once the backend sends its review prompt, choose **Review trip confirmation** and then **Confirm my trip**, or reply `yes` in chat. Both confirmation actions use the current chat session. If editing lodging triggers a new review prompt, confirm the updated details as well.

The hotel demo supports New York stays of at least two days for two adults in one room, in USD, with a full-stay accommodation budget. Compare up to three returned offers, or select one to include its quote in the trip and budget views. Selection is local to the browser tab and does not place a booking. The budget balance subtracts the selected stay from the group budget. Other trip costs are unestimated.

Daily itinerary is a future experience. Account settings and saved trips from the Stitch reference have no backend support.

## Photography

The Stitch photo URLs required Google sign-in. The landing page follows the reference's destination lineup using locally bundled alternatives from Unsplash:

- [Amalfi Coast by Sebastian Leonhardt](https://unsplash.com/photos/positano-village-on-amalfi-coast-PkWac9CLWVA)
- [Kyoto by lastmayday](https://unsplash.com/photos/kinkaku-ji-temple-in-kyoto-50YBZ5pSNEk)
- [Swiss Alps](https://unsplash.com/photos/wooden-chalets-nestled-on-a-snowy-mountainside-72ehzxwCZIw)
- [Paris by Nikita Pishchugin](https://unsplash.com/photos/sunny-paris-street-with-haussmann-buildings-and-vehicles-vdHTVxk2KbU)
- [Ubud by Paolo Nicolello](https://unsplash.com/photos/rice-terraces-on-mountain-side-under-blue-sky-at-daytime-yAz5rCf87H8)
- [Santorini](https://images.unsplash.com/photo-1533105079780-92b9be482077)
- [Marrakech by Alexander Psiuk](https://unsplash.com/photos/a-relaxing-courtyard-with-a-pool-and-wooden-door-m4F-2C_4Nbw)
