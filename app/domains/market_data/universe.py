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
    """Return all static catalog entries (NIFTY 50 + benchmark + context index)."""
    return (*NIFTY50_SEED, BENCHMARK_SEED, CONTEXT_INDEX_SEED)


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
