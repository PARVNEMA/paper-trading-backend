"""Seed definitions for NIFTY 50 constituents, benchmark, index, and NSE holidays."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date


@dataclass(frozen=True)
class SeedStock:
    """Static seed entry for a stock, benchmark ETF, or market index."""

    symbol: str
    company_name: str
    sector: str | None = None
    aliases: tuple[str, ...] = ()
    is_benchmark: bool = False
    is_index: bool = False

    @property
    def aliases_json(self) -> list[str]:
        """Alias list matching ``Stock.aliases_json`` for duck-typed catalog helpers."""
        return list(self.aliases)


BENCHMARK_SEED = SeedStock(
    symbol="NIFTYBEES.NS",
    company_name="Nippon India ETF Nifty 50 BeES",
    sector="ETF",
    aliases=("NIFTYBEES", "Nifty BeES"),
    is_benchmark=True,
)

CONTEXT_INDEX_SEED = SeedStock(
    symbol="^NSEI",
    company_name="NIFTY 50 Index",
    sector="Index",
    aliases=("NIFTY", "NIFTY 50"),
    is_index=True,
)

NIFTY50_EFFECTIVE_FROM = date(2026, 1, 1)

NIFTY50_SEED: tuple[SeedStock, ...] = (
    SeedStock("ADANIENT.NS", "Adani Enterprises Limited", "Metals & Mining", ("Adani Enterprises",)),
    SeedStock("ADANIPORTS.NS", "Adani Ports and Special Economic Zone Limited", "Infrastructure", ("Adani Ports",)),
    SeedStock("APOLLOHOSP.NS", "Apollo Hospitals Enterprise Limited", "Healthcare", ("Apollo Hospitals",)),
    SeedStock("ASIANPAINT.NS", "Asian Paints Limited", "Consumer Durables", ("Asian Paints",)),
    SeedStock("AXISBANK.NS", "Axis Bank Limited", "Financial Services", ("Axis Bank",)),
    SeedStock("BAJAJ-AUTO.NS", "Bajaj Auto Limited", "Automobile", ("Bajaj Auto",)),
    SeedStock("BAJAJFINSV.NS", "Bajaj Finserv Limited", "Financial Services", ("Bajaj Finserv",)),
    SeedStock("BAJFINANCE.NS", "Bajaj Finance Limited", "Financial Services", ("Bajaj Finance",)),
    SeedStock("BEL.NS", "Bharat Electronics Limited", "Capital Goods", ("Bharat Electronics", "BEL")),
    SeedStock("BHARTIARTL.NS", "Bharti Airtel Limited", "Telecommunication", ("Airtel", "Bharti Airtel")),
    SeedStock("BPCL.NS", "Bharat Petroleum Corporation Limited", "Energy", ("BPCL", "Bharat Petroleum")),
    SeedStock("BRITANNIA.NS", "Britannia Industries Limited", "FMCG", ("Britannia",)),
    SeedStock("CIPLA.NS", "Cipla Limited", "Healthcare", ("Cipla",)),
    SeedStock("COALINDIA.NS", "Coal India Limited", "Energy", ("Coal India",)),
    SeedStock("DRREDDY.NS", "Dr. Reddy's Laboratories Limited", "Healthcare", ("Dr Reddy", "Dr. Reddy's")),
    SeedStock("EICHERMOT.NS", "Eicher Motors Limited", "Automobile", ("Eicher Motors", "Royal Enfield")),
    SeedStock("GRASIM.NS", "Grasim Industries Limited", "Construction Materials", ("Grasim",)),
    SeedStock("HCLTECH.NS", "HCL Technologies Limited", "Information Technology", ("HCL Tech", "HCLTech")),
    SeedStock("HDFCBANK.NS", "HDFC Bank Limited", "Financial Services", ("HDFC Bank",)),
    SeedStock("HDFCLIFE.NS", "HDFC Life Insurance Company Limited", "Financial Services", ("HDFC Life",)),
    SeedStock("HEROMOTOCO.NS", "Hero MotoCorp Limited", "Automobile", ("Hero MotoCorp",)),
    SeedStock("HINDALCO.NS", "Hindalco Industries Limited", "Metals & Mining", ("Hindalco",)),
    SeedStock("HINDUNILVR.NS", "Hindustan Unilever Limited", "FMCG", ("HUL", "Hindustan Unilever")),
    SeedStock("ICICIBANK.NS", "ICICI Bank Limited", "Financial Services", ("ICICI Bank",)),
    SeedStock("INDUSINDBK.NS", "IndusInd Bank Limited", "Financial Services", ("IndusInd Bank",)),
    SeedStock("INFY.NS", "Infosys Limited", "Information Technology", ("Infosys",)),
    SeedStock("ITC.NS", "ITC Limited", "FMCG", ("ITC",)),
    SeedStock("JSWSTEEL.NS", "JSW Steel Limited", "Metals & Mining", ("JSW Steel",)),
    SeedStock("KOTAKBANK.NS", "Kotak Mahindra Bank Limited", "Financial Services", ("Kotak Bank", "Kotak Mahindra")),
    SeedStock("LT.NS", "Larsen & Toubro Limited", "Construction", ("L&T", "Larsen & Toubro")),
    SeedStock("M&M.NS", "Mahindra & Mahindra Limited", "Automobile", ("M&M", "Mahindra")),
    SeedStock("MARUTI.NS", "Maruti Suzuki India Limited", "Automobile", ("Maruti", "Maruti Suzuki")),
    SeedStock("NESTLEIND.NS", "Nestle India Limited", "FMCG", ("Nestle India",)),
    SeedStock("NTPC.NS", "NTPC Limited", "Power", ("NTPC",)),
    SeedStock("ONGC.NS", "Oil and Natural Gas Corporation Limited", "Energy", ("ONGC",)),
    SeedStock("POWERGRID.NS", "Power Grid Corporation of India Limited", "Power", ("Power Grid",)),
    SeedStock("RELIANCE.NS", "Reliance Industries Limited", "Energy", ("Reliance", "RIL")),
    SeedStock("SBILIFE.NS", "SBI Life Insurance Company Limited", "Financial Services", ("SBI Life",)),
    SeedStock("SBIN.NS", "State Bank of India", "Financial Services", ("SBI", "State Bank of India")),
    SeedStock("SHRIRAMFIN.NS", "Shriram Finance Limited", "Financial Services", ("Shriram Finance",)),
    SeedStock("SUNPHARMA.NS", "Sun Pharmaceutical Industries Limited", "Healthcare", ("Sun Pharma",)),
    SeedStock("TATACONSUM.NS", "Tata Consumer Products Limited", "FMCG", ("Tata Consumer",)),
    SeedStock("TATAMOTORS.NS", "Tata Motors Limited", "Automobile", ("Tata Motors",)),
    SeedStock("TATASTEEL.NS", "Tata Steel Limited", "Metals & Mining", ("Tata Steel",)),
    SeedStock("TCS.NS", "Tata Consultancy Services Limited", "Information Technology", ("TCS",)),
    SeedStock("TECHM.NS", "Tech Mahindra Limited", "Information Technology", ("Tech Mahindra",)),
    SeedStock("TITAN.NS", "Titan Company Limited", "Consumer Durables", ("Titan",)),
    SeedStock("TRENT.NS", "Trent Limited", "Consumer Services", ("Trent",)),
    SeedStock("ULTRACEMCO.NS", "UltraTech Cement Limited", "Construction Materials", ("UltraTech",)),
    SeedStock("WIPRO.NS", "Wipro Limited", "Information Technology", ("Wipro",)),
)

NIFTY_NEXT50_SEED: tuple[SeedStock, ...] = (
    SeedStock("ABB.NS", "ABB India Limited", "Capital Goods", ("ABB", "ABB India")),
    SeedStock("ADANIENSOL.NS", "Adani Energy Solutions Limited", "Power", ("Adani Energy",)),
    SeedStock("ADANIGREEN.NS", "Adani Green Energy Limited", "Power", ("Adani Green",)),
    SeedStock("ADANIPOWER.NS", "Adani Power Limited", "Power", ("Adani Power",)),
    SeedStock("AMBUJACEM.NS", "Ambuja Cements Limited", "Construction Materials", ("Ambuja Cement",)),
    SeedStock("ATGL.NS", "Adani Total Gas Limited", "Energy", ("Adani Total Gas", "ATGL")),
    SeedStock("AUROPHARMA.NS", "Aurobindo Pharma Limited", "Healthcare", ("Aurobindo Pharma",)),
    SeedStock("BAJAJHLDNG.NS", "Bajaj Holdings & Investment Limited", "Financial Services", ("Bajaj Holdings",)),
    SeedStock("BANKBARODA.NS", "Bank of Baroda", "Financial Services", ("Bank of Baroda", "BoB")),
    SeedStock("BOSCHLTD.NS", "Bosch Limited", "Automobile", ("Bosch",)),
    SeedStock("CANBK.NS", "Canara Bank", "Financial Services", ("Canara Bank",)),
    SeedStock("CGPOWER.NS", "CG Power and Industrial Solutions Limited", "Capital Goods", ("CG Power",)),
    SeedStock(
        "CHOLAFIN.NS",
        "Cholamandalam Investment and Finance Company Limited",
        "Financial Services",
        ("Chola Finance", "Cholamandalam"),
    ),
    SeedStock("COLPAL.NS", "Colgate-Palmolive (India) Limited", "FMCG", ("Colgate",)),
    SeedStock("DABUR.NS", "Dabur India Limited", "FMCG", ("Dabur",)),
    SeedStock("DIVISLAB.NS", "Divi's Laboratories Limited", "Healthcare", ("Divis Lab", "Divi's Lab")),
    SeedStock("DLF.NS", "DLF Limited", "Realty", ("DLF",)),
    SeedStock("DMART.NS", "Avenue Supermarts Limited", "Consumer Services", ("DMart", "Avenue Supermarts")),
    SeedStock("ETERNAL.NS", "Eternal Limited", "Consumer Services", ("Eternal", "Zomato")),
    SeedStock("GAIL.NS", "GAIL (India) Limited", "Energy", ("GAIL",)),
    SeedStock("GODREJCP.NS", "Godrej Consumer Products Limited", "FMCG", ("Godrej Consumer", "GCPL")),
    SeedStock("HAL.NS", "Hindustan Aeronautics Limited", "Capital Goods", ("HAL", "Hindustan Aeronautics")),
    SeedStock("HAVELLS.NS", "Havells India Limited", "Consumer Durables", ("Havells",)),
    SeedStock("HYUNDAI.NS", "Hyundai Motor India Limited", "Automobile", ("Hyundai", "Hyundai India")),
    SeedStock(
        "ICICIGI.NS",
        "ICICI Lombard General Insurance Company Limited",
        "Financial Services",
        ("ICICI Lombard",),
    ),
    SeedStock(
        "ICICIPRULI.NS",
        "ICICI Prudential Life Insurance Company Limited",
        "Financial Services",
        ("ICICI Pru Life", "ICICI Prudential"),
    ),
    SeedStock("INDHOTEL.NS", "The Indian Hotels Company Limited", "Consumer Services", ("Indian Hotels", "Taj")),
    SeedStock("INDIGO.NS", "InterGlobe Aviation Limited", "Services", ("IndiGo", "InterGlobe")),
    SeedStock("IOC.NS", "Indian Oil Corporation Limited", "Energy", ("Indian Oil", "IOC")),
    SeedStock(
        "IRFC.NS",
        "Indian Railway Finance Corporation Limited",
        "Financial Services",
        ("IRFC",),
    ),
    SeedStock("JINDALSTEL.NS", "Jindal Steel & Power Limited", "Metals & Mining", ("Jindal Steel",)),
    SeedStock("JIOFIN.NS", "Jio Financial Services Limited", "Financial Services", ("Jio Financial", "JioFin")),
    SeedStock("LICI.NS", "Life Insurance Corporation of India", "Financial Services", ("LIC", "LIC India")),
    SeedStock("LODHA.NS", "Macrotech Developers Limited", "Realty", ("Lodha", "Macrotech")),
    SeedStock("LTIM.NS", "LTIMindtree Limited", "Information Technology", ("LTIMindtree", "Mindtree")),
    SeedStock("LUPIN.NS", "Lupin Limited", "Healthcare", ("Lupin",)),
    SeedStock("MARICO.NS", "Marico Limited", "FMCG", ("Marico",)),
    SeedStock("MAXHEALTH.NS", "Max Healthcare Institute Limited", "Healthcare", ("Max Healthcare",)),
    SeedStock("MOTHERSON.NS", "Samvardhana Motherson International Limited", "Automobile", ("Motherson",)),
    SeedStock("NAUKRI.NS", "Info Edge (India) Limited", "Consumer Services", ("Naukri", "Info Edge")),
    SeedStock("PFC.NS", "Power Finance Corporation Limited", "Financial Services", ("PFC", "Power Finance")),
    SeedStock("PIDILITIND.NS", "Pidilite Industries Limited", "Chemicals", ("Pidilite", "Fevicol")),
    SeedStock("PNB.NS", "Punjab National Bank", "Financial Services", ("PNB",)),
    SeedStock("RECLTD.NS", "REC Limited", "Financial Services", ("REC",)),
    SeedStock("SBICARD.NS", "SBI Cards and Payment Services Limited", "Financial Services", ("SBI Card",)),
    SeedStock("SHREECEM.NS", "Shree Cement Limited", "Construction Materials", ("Shree Cement",)),
    SeedStock("SIEMENS.NS", "Siemens Limited", "Capital Goods", ("Siemens",)),
    SeedStock("TATAPOWER.NS", "Tata Power Company Limited", "Power", ("Tata Power",)),
    SeedStock("TORNTPHARM.NS", "Torrent Pharmaceuticals Limited", "Healthcare", ("Torrent Pharma",)),
    SeedStock("TVSMOTOR.NS", "TVS Motor Company Limited", "Automobile", ("TVS Motor", "TVS")),
)

NIFTY100_SEED: tuple[SeedStock, ...] = (*NIFTY50_SEED, *NIFTY_NEXT50_SEED)

# Representative NSE holidays for seeding 2026 calendar (update from official NSE circular as needed).
NSE_SEED_HOLIDAYS_2026: tuple[tuple[date, str], ...] = (
    (date(2026, 1, 26), "Republic Day"),
    (date(2026, 3, 3), "Holi"),
    (date(2026, 3, 20), "Id-Ul-Fitr (Ramzan Eid)"),
    (date(2026, 3, 26), "Shri Ram Navami"),
    (date(2026, 4, 3), "Good Friday"),
    (date(2026, 4, 14), "Dr. Baba Saheb Ambedkar Jayanti"),
    (date(2026, 5, 1), "Maharashtra Day"),
    (date(2026, 5, 27), "Bakri Eid"),
    (date(2026, 8, 15), "Independence Day"),
    (date(2026, 10, 2), "Mahatma Gandhi Jayanti"),
    (date(2026, 10, 20), "Dussehra"),
    (date(2026, 11, 9), "Diwali Laxmi Pujan"),
    (date(2026, 11, 10), "Diwali Balipratipada"),
    (date(2026, 11, 24), "Gurunanak Jayanti"),
    (date(2026, 12, 25), "Christmas"),
)


def all_seed_stocks() -> tuple[SeedStock, ...]:
    """Return all static catalog entries (NIFTY 100 + benchmark + context index)."""
    return (*NIFTY100_SEED, BENCHMARK_SEED, CONTEXT_INDEX_SEED)


_SEED_BY_SYMBOL: dict[str, SeedStock] = {s.symbol.upper(): s for s in all_seed_stocks()}


def get_seed_stock(symbol: str) -> SeedStock | None:
    """Return the static catalog entry for ``symbol`` (case-insensitive), if known."""
    return _SEED_BY_SYMBOL.get(symbol.strip().upper())


def search_seed_stocks(
    *,
    search: str | None = None,
    sector: str | None = None,
    include_non_equity: bool = True,
) -> list[SeedStock]:
    """Filter the in-memory NIFTY 50 catalog by search term, sector, or asset type."""
    term = search.strip().lower() if search else None
    results: list[SeedStock] = []
    for seed in all_seed_stocks():
        if not include_non_equity and (seed.is_benchmark or seed.is_index):
            continue
        if sector and seed.sector != sector:
            continue
        if term:
            in_symbol = term in seed.symbol.lower()
            in_name = term in seed.company_name.lower()
            in_alias = any(term in a.lower() for a in seed.aliases)
            if not (in_symbol or in_name or in_alias):
                continue
        results.append(seed)
    results.sort(key=lambda s: s.symbol)
    return results
