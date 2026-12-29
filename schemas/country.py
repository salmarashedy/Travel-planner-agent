import pycountry


# Names pycountry doesn't know.
# "Korea" is left out on purpose so the bot asks.
COUNTRY_ALIASES: dict[str, str] = {
    "uk": "United Kingdom",
    "u.k.": "United Kingdom",
    "britain": "United Kingdom",
    "great britain": "United Kingdom",
    "england": "United Kingdom",
    "scotland": "United Kingdom",
    "wales": "United Kingdom",
    "america": "United States",
    "us": "United States",
    "u.s.": "United States",
    "u.s.a.": "United States",
    "united states of america": "United States",
    "uae": "United Arab Emirates",
    "emirates": "United Arab Emirates",
    "russia": "Russian Federation",
    "turkey": "Türkiye",
    "turkiye": "Türkiye",
    "holland": "Netherlands",
    "the netherlands": "Netherlands",
    "italia": "Italy",
    "espana": "Spain",
    "españa": "Spain",
    "deutschland": "Germany",
    "palestine": "Palestine, State of",
    "ivory coast": "Côte d'Ivoire",
    "cape verde": "Cabo Verde",
    "macedonia": "North Macedonia",
    "swaziland": "Eswatini",
    "burma": "Myanmar",
    "vatican": "Holy See (Vatican City State)",
    "vatican city": "Holy See (Vatican City State)",
    "brunei": "Brunei Darussalam",
    "micronesia": "Micronesia, Federated States of",
}


DISPLAY_NAMES: dict[str, str] = {
    "Russian Federation": "Russia",
    "Türkiye": "Turkey",
    "Palestine, State of": "Palestine",
    "Holy See (Vatican City State)": "Vatican City",
    "Brunei Darussalam": "Brunei",
    "Micronesia, Federated States of": "Micronesia",
}


NATIONALITY_ALIASES: dict[str, str] = {
    "egyptian": "EG",
    "american": "US",
    "british": "GB",
    "english": "GB",
    "scottish": "GB",
    "welsh": "GB",
    "italian": "IT",
    "french": "FR",
    "german": "DE",
    "spanish": "ES",
    "portuguese": "PT",
    "dutch": "NL",
    "belgian": "BE",
    "swiss": "CH",
    "austrian": "AT",
    "greek": "GR",
    "turkish": "TR",
    "russian": "RU",
    "ukrainian": "UA",
    "polish": "PL",
    "swedish": "SE",
    "norwegian": "NO",
    "danish": "DK",
    "finnish": "FI",
    "irish": "IE",
    "romanian": "RO",
    "hungarian": "HU",
    "czech": "CZ",
    "indian": "IN",
    "pakistani": "PK",
    "bangladeshi": "BD",
    "chinese": "CN",
    "japanese": "JP",
    "taiwanese": "TW",
    "south korean": "KR",
    "north korean": "KP",
    "thai": "TH",
    "vietnamese": "VN",
    "indonesian": "ID",
    "malaysian": "MY",
    "singaporean": "SG",
    "filipino": "PH",
    "filipina": "PH",
    "australian": "AU",
    "new zealander": "NZ",
    "canadian": "CA",
    "mexican": "MX",
    "brazilian": "BR",
    "argentinian": "AR",
    "argentine": "AR",
    "colombian": "CO",
    "chilean": "CL",
    "peruvian": "PE",
    "saudi": "SA",
    "saudi arabian": "SA",
    "emirati": "AE",
    "qatari": "QA",
    "kuwaiti": "KW",
    "bahraini": "BH",
    "omani": "OM",
    "jordanian": "JO",
    "lebanese": "LB",
    "syrian": "SY",
    "palestinian": "PS",
    "iraqi": "IQ",
    "iranian": "IR",
    "yemeni": "YE",
    "moroccan": "MA",
    "algerian": "DZ",
    "tunisian": "TN",
    "libyan": "LY",
    "sudanese": "SD",
    "ethiopian": "ET",
    "kenyan": "KE",
    "nigerian": "NG",
    "ghanaian": "GH",
    "south african": "ZA",
}


def normalize_country(value: str) -> str:
    """Convert a country name or code into a readable country name."""

    text = value.strip()

    if not text:
        raise ValueError("Country cannot be empty.")

    lookup_name = COUNTRY_ALIASES.get(text.lower(), text)

    try:
        country = pycountry.countries.lookup(lookup_name)

    except LookupError:
        raise ValueError(
            f"I don't recognise '{text}' as a country. "
            "Could you write the country's full name?"
        ) from None

    name = getattr(country, "common_name", None) or country.name

    return DISPLAY_NAMES.get(name, name)


def get_country_code(value: str) -> str:
    """Convert a country name into an ISO alpha-2 country code."""

    text = value.strip()

    if not text:
        raise ValueError("Country cannot be empty.")

    lookup_name = COUNTRY_ALIASES.get(text.lower(), text)

    try:
        return pycountry.countries.lookup(lookup_name).alpha_2

    except LookupError:
        raise ValueError(
            f"Could not find a country code for '{value}'."
        ) from None


def normalize_nationality(value: str) -> str:
    """Convert a nationality, country name or country code to ISO alpha-2."""

    if not isinstance(value, str):
        raise ValueError("Nationality must be a string.")

    text = " ".join(value.strip().split())

    if not text:
        raise ValueError("Nationality cannot be empty.")

    nationality = text.casefold()

    if nationality in NATIONALITY_ALIASES:
        return NATIONALITY_ALIASES[nationality]

    try:
        return get_country_code(text)

    except ValueError:
        raise ValueError(
            f"I don't recognise '{text}' as a nationality. "
            "Please provide your nationality or country of citizenship."
        ) from None