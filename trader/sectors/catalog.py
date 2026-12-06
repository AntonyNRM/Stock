"""Indian market sectors: representative stocks, news searches, keywords and long-term themes.

The `themes` scores are a built-in starting view (Dec 2026) of each sector's structural
outlook per horizon (-1 very bad .. +1 very good). They are blended with live data
(prices, news, results) and, when the Claude analyst is on, with Claude's yearly-horizon view.
"""
from __future__ import annotations

import re

H = ("2y", "3y", "5y", "10y")


def S(name, reps, query, keywords, themes, thesis, risks):
    return {"name": name, "reps": reps, "query": query, "keywords": keywords,
            "themes": dict(zip(H, themes)), "thesis": thesis, "risks": risks}


SECTORS: dict[str, dict] = {
    "BANKS": S("Private banks", ["HDFCBANK", "ICICIBANK", "KOTAKBANK", "AXISBANK", "INDUSINDBK"],
               "India private banks sector", ["private bank", "banking sector", "bank credit growth", "deposit growth", "net interest margin", "NIM"],
               (.3, .35, .4, .4), "Loan growth tracks GDP; India still has low credit-to-GDP, so banks compound for decades.",
               "Margin squeeze when RBI cuts rates, deposit competition, unsecured-loan stress."),
    "PSUBANKS": S("Public sector banks", ["SBIN", "BANKBARODA", "PNB", "CANBK", "UNIONBANK"],
                  "PSU banks India", ["PSU bank", "public sector bank", "state-run bank", "state-owned bank"],
                  (.1, .1, .05, 0), "Balance sheets are cleaned up and valuations are cheap.",
                  "Government control, lag in technology, cyclical bad loans."),
    "FINSERV": S("Financial services (NBFC, insurance, AMC, brokers)", ["BAJFINANCE", "BAJAJFINSV", "SBILIFE", "HDFCLIFE", "HDFCAMC"],
                 "India NBFC insurance mutual fund industry", ["NBFC", "insurance", "insurer", "mutual fund", "AMC", "SIP inflow", "broking", "wealth management", "fintech lending"],
                 (.35, .45, .55, .6), "Very low insurance and mutual-fund penetration; SIP flows keep rising; savings are moving from gold and FDs to markets.",
                 "Regulators tightening (SEBI F&O curbs hit brokers), credit cycle for lenders."),
    "IT": S("IT services", ["TCS", "INFY", "HCLTECH", "WIPRO", "TECHM"],
            "Indian IT services sector outlook", ["IT services", "IT sector", "IT stocks", "software exports", "deal wins", "H-1B", "tech spending"],
            (-.1, -.05, 0, .05), "Huge global client base; can re-skill into AI services over time.",
            "AI automating coding and support work cuts billable hours; US tariffs and H-1B costs; slow client spending."),
    "PHARMA": S("Pharma", ["SUNPHARMA", "DRREDDY", "CIPLA", "DIVISLAB", "LUPIN"],
                "Indian pharma sector outlook", ["pharma", "drugmaker", "USFDA", "generic", "API maker", "CDMO", "semaglutide"],
                (.2, .25, .3, .3), "Pharmacy of the world: US generics, China+1 shift in APIs and CDMO, GLP-1 generics as patents expire.",
                "USFDA inspection risk, US drug-price and tariff policy."),
    "HEALTHCARE": S("Hospitals and diagnostics", ["APOLLOHOSP", "MAXHEALTH", "FORTIS", "NH", "LALPATHLAB"],
                    "India hospital healthcare sector", ["hospital", "healthcare", "diagnostic", "bed capacity", "health insurance"],
                    (.35, .45, .55, .6), "India is short of hospital beds; rising health insurance and an ageing population drive demand.",
                    "High valuations; government price caps."),
    "AUTO": S("Autos and auto parts", ["MARUTI", "M&M", "BAJAJ-AUTO", "EICHERMOT", "TVSMOTOR"],
              "India auto sales sector outlook", ["auto sales", "automobile", "two-wheeler", "passenger vehicle", "car sales", "auto component", "tractor", "EV sales"],
              (.2, .2, .2, .15), "GST cut lifted demand; premium bikes and SUVs; exports of components.",
              "EVs disrupt engine-based makers and parts suppliers; cyclical demand."),
    "FMCG": S("FMCG (daily consumer goods)", ["HINDUNILVR", "ITC", "NESTLEIND", "BRITANNIA", "DABUR"],
              "India FMCG sector demand", ["FMCG", "consumer goods", "rural demand", "packaged food", "volume growth"],
              (0, .05, .1, .15), "Steady demand; rural recovery and GST cuts help.",
              "Quick-commerce and D2C brands eat into big brands; slow volume growth; expensive valuations."),
    "METALS": S("Metals and mining", ["TATASTEEL", "JSWSTEEL", "HINDALCO", "VEDL", "JINDALSTEL"],
                "India steel metal sector outlook", ["steel", "aluminium", "copper", "metal prices", "iron ore", "mining", "safeguard duty"],
                (.05, 0, -.05, -.1), "Infrastructure and housing demand in India; safeguard duties on cheap imports.",
                "Chinese over-supply, very cyclical, carbon taxes (EU CBAM) hurt steel exports."),
    "OIL_GAS": S("Oil and gas", ["RELIANCE", "ONGC", "BPCL", "IOC", "GAIL"],
                 "India oil gas sector refiners", ["crude oil", "refiner", "oil marketing", "OMC", "natural gas", "petrol diesel", "refining margin"],
                 (-.05, -.1, -.2, -.35), "Cash-rich, dividend paying; gas demand still growing.",
                 "Long-term shift to EVs and renewables shrinks fuel demand; crude price swings; government price control."),
    "POWER": S("Power and renewables", ["NTPC", "POWERGRID", "TATAPOWER", "ADANIGREEN", "NHPC"],
               "India power demand renewable energy sector", ["power demand", "electricity", "renewable", "solar", "wind energy", "transmission", "green energy", "data centre power"],
               (.35, .45, .55, .6), "Electricity demand rising fast (data centres, EVs, cooling); 500 GW clean-energy target; transmission build-out.",
               "Execution delays, high valuations, payment delays from state utilities."),
    "CAPGOODS": S("Capital goods and infrastructure", ["LT", "SIEMENS", "ABB", "BHEL", "CUMMINSIND"],
                  "India capital goods infrastructure capex", ["capex", "infrastructure", "capital goods", "order book", "order inflow", "railway", "construction"],
                  (.3, .35, .4, .4), "Government and private capex cycle: roads, rail, power equipment, factories.",
                  "Capex slowdown if government spending is cut; rich valuations."),
    "DEFENCE": S("Defence", ["HAL", "BEL", "BDL", "MAZDOCK", "COCHINSHIP"],
                 "India defence sector orders", ["defence", "defense", "missile", "fighter jet", "warship", "military", "DRDO"],
                 (.3, .4, .5, .5), "Rising defence budget, made-in-India push and export orders.",
                 "Very high valuations; orders come in lumps."),
    "REALTY": S("Real estate", ["DLF", "GODREJPROP", "OBEROIRLTY", "PRESTIGE", "LODHA"],
                "India real estate housing sales", ["real estate", "housing sales", "property", "realty", "home loan", "residential"],
                (.05, .1, .15, .2), "Urbanisation and household formation over decades.",
                "Very sensitive to interest rates; sales cycles turn quickly."),
    "CEMENT": S("Cement", ["ULTRACEMCO", "SHREECEM", "AMBUJACEM", "ACC", "DALBHARAT"],
                "India cement sector demand prices", ["cement"],
                (.1, .15, .15, .15), "Housing and infrastructure keep demand rising; industry is consolidating.",
                "Price wars, fuel costs."),
    "TELECOM": S("Telecom", ["BHARTIARTL", "INDUSTOWER", "IDEA", "TATACOMM"],
                 "India telecom tariff hike sector", ["telecom", "tariff hike", "5G", "ARPU", "subscriber"],
                 (.25, .25, .25, .2), "Three-player market with rising tariffs and data use.",
                 "Vodafone Idea dues, heavy capex."),
    "CHEMICALS": S("Specialty chemicals", ["PIDILITIND", "SRF", "DEEPAKNTR", "AARTIIND", "NAVINFLUOR"],
                   "India specialty chemicals sector", ["specialty chemical", "chemical", "fluorochemical", "China plus one", "anti-dumping"],
                   (0, .1, .2, .25), "Global buyers shifting supply from China to India over time.",
                   "Cheap Chinese exports pressure prices now; demand is cyclical."),
    "AGRI": S("Agrochemicals and fertilisers", ["PIIND", "UPL", "COROMANDEL", "CHAMBLFERT", "BAYERCROP"],
              "India agrochemical fertiliser sector", ["agrochemical", "fertiliser", "fertilizer", "crop protection", "monsoon", "kharif", "rabi"],
              (.05, .1, .15, .2), "Food demand and farm productivity push.",
              "Monsoon dependence, Chinese competition, subsidy changes."),
    "CONSUMER": S("Consumer, retail and durables", ["TITAN", "TRENT", "DMART", "HAVELLS", "VOLTAS"],
                  "India retail consumer durables demand", ["retail", "jewellery", "consumer durable", "air conditioner", "apparel", "discretionary", "premiumisation"],
                  (.25, .3, .4, .45), "Rising incomes and premium spending; organised retail gaining share.",
                  "High valuations; spending slows when the economy slows."),
    "EMS": S("Electronics manufacturing and semiconductors", ["DIXON", "KAYNES", "AMBER", "SYRMA", "CGPOWER"],
             "India electronics manufacturing semiconductor", ["electronics manufacturing", "EMS", "semiconductor", "chip", "PLI scheme", "smartphone exports", "OSAT"],
             (.35, .45, .55, .6), "PLI schemes, Apple supply chain moving to India, first chip plants.",
             "Thin margins, customer concentration, very high valuations."),
    "PLATFORMS": S("Internet platforms and fintech", ["ETERNAL", "SWIGGY", "PAYTM", "NYKAA", "POLICYBZR"],
                   "India internet platforms quick commerce fintech stocks", ["quick commerce", "food delivery", "e-commerce", "fintech", "new-age", "digital payments"],
                   (.25, .35, .45, .5), "Young, digital consumers; platforms turning profitable.",
                   "Cash burn in quick commerce, regulation, competition from global giants."),
    "MEDIA": S("Media and entertainment", ["ZEEL", "SUNTV", "PVRINOX", "NAZARA", "SAREGAMA"],
               "India media entertainment sector advertising", ["broadcaster", "TV advertising", "media", "OTT", "box office", "multiplex", "gaming"],
               (-.15, -.2, -.25, -.3), "Music rights and theatres can still grow.",
               "TV viewers and ad money moving to YouTube and global apps; the 2025 real-money gaming ban."),
}

# Stocks we know (Nifty 50 + common holdings). Anything else is looked up on Yahoo Finance.
STOCK_SECTOR = {s: k for k, v in SECTORS.items() for s in v["reps"]}
STOCK_SECTOR.update({
    "ASIANPAINT": "CONSUMER", "ADANIENT": "CAPGOODS", "ADANIPORTS": "CAPGOODS", "BEL": "DEFENCE",
    "COALINDIA": "METALS", "GRASIM": "CEMENT", "JIOFIN": "FINSERV", "SHRIRAMFIN": "FINSERV",
    "TATACONSUM": "FMCG", "TATAMOTORS": "AUTO", "TMPV": "AUTO", "TMCV": "AUTO", "INDIGO": "CONSUMER",
    "LTIM": "IT", "HDFCLIFE": "FINSERV", "BAJAJFINSV": "FINSERV", "APOLLOHOSP": "HEALTHCARE",
    "TILAK": "FMCG", "MSUMI": "AUTO", "HBLENGINE": "DEFENCE", "PRIVISCL": "CHEMICALS", "SONACOMS": "AUTO",
    "GROWW": "FINSERV", "FLUOROCHEM": "CHEMICALS", "LGBBROSLTD": "AUTO", "MOTHERSON": "AUTO",
    "ITBEES": "IT", "BANKBEES": "BANKS", "PSUBNKBEES": "PSUBANKS", "PHARMABEES": "PHARMA",
    "AUTOBEES": "AUTO", "INFRABEES": "CAPGOODS", "CPSEETF": "POWER",
})
ETFS_BROAD = {"NIFTYBEES", "JUNIORBEES", "SETFNIF50", "GOLDBEES", "SILVERBEES", "LIQUIDBEES", "MON100", "MAFANG"}

# Yahoo Finance industry/sector words -> our sector
YAHOO_MAP = [
    (r"bank", "BANKS"), (r"insurance|credit services|capital markets|asset management|financial", "FINSERV"),
    (r"software|information technology|it services", "IT"), (r"drug|pharma|biotech", "PHARMA"),
    (r"medical care|diagnostic|health", "HEALTHCARE"), (r"auto|vehicle", "AUTO"),
    (r"packaged foods|household|tobacco|beverage|personal products|confection|farm products", "FMCG"),
    (r"steel|aluminum|metal|mining|coal|copper", "METALS"), (r"oil|gas|refin", "OIL_GAS"),
    (r"utilities|renewable|power", "POWER"), (r"aerospace|defense", "DEFENCE"),
    (r"machinery|engineering|construction|electrical equipment|industrial", "CAPGOODS"),
    (r"real estate", "REALTY"), (r"building materials", "CEMENT"), (r"telecom", "TELECOM"),
    (r"agricultural inputs", "AGRI"), (r"chemical", "CHEMICALS"),
    (r"electronic|semiconductor", "EMS"),
    (r"retail|apparel|luxury|furnishing|restaurant|leisure|footwear|appliance", "CONSUMER"),
    (r"internet", "PLATFORMS"), (r"entertainment|broadcast|publishing|media", "MEDIA"),
]


def yahoo_to_sector(sector: str | None, industry: str | None) -> str | None:
    for text in (industry or "", sector or ""):
        t = text.lower()
        for pat, key in YAHOO_MAP:
            if t and re.search(pat, t):
                return key
    return None


_KW = {k: re.compile(r"\b(" + "|".join(re.escape(w) for w in v["keywords"]) + r")\b", re.I) for k, v in SECTORS.items()}


def tag_sectors(text: str, symbols: list[str] | None = None) -> list[str]:
    """Which sectors a headline is about: keywords plus any tagged stock symbols."""
    out = {STOCK_SECTOR[s] for s in (symbols or []) if s in STOCK_SECTOR}
    for k, rx in _KW.items():
        if rx.search(text):
            out.add(k)
    return sorted(out)

# More stocks to rank inside each sector (on top of the representative stocks above).
EXTRA = {
    "BANKS": ["FEDERALBNK", "IDFCFIRSTB", "BANDHANBNK"], "PSUBANKS": ["INDIANB", "BANKINDIA"],
    "FINSERV": ["SHRIRAMFIN", "CHOLAFIN", "ICICIGI", "JIOFIN", "ANGELONE", "MUTHOOTFIN"],
    "IT": ["LTIM", "PERSISTENT", "COFORGE", "MPHASIS"], "PHARMA": ["TORNTPHARM", "ZYDUSLIFE", "MANKIND", "AUROPHARMA"],
    "HEALTHCARE": ["METROPOLIS", "MEDANTA", "KIMS"], "AUTO": ["HEROMOTOCO", "TMPV", "MOTHERSON", "BOSCHLTD", "SONACOMS", "UNOMINDA"],
    "FMCG": ["TATACONSUM", "GODREJCP", "MARICO", "COLPAL", "VBL"], "METALS": ["COALINDIA", "NMDC", "SAIL", "NATIONALUM"],
    "OIL_GAS": ["HINDPETRO", "PETRONET", "OIL"], "POWER": ["ADANIPOWER", "JSWENERGY", "TORNTPOWER", "SUZLON", "IREDA"],
    "CAPGOODS": ["ADANIPORTS", "POLYCAB", "KEI", "HAVELLS", "THERMAX"], "DEFENCE": ["BEML", "DATAPATTNS", "SOLARINDS"],
    "REALTY": ["PHOENIXLTD", "BRIGADE"], "CEMENT": ["GRASIM", "JKCEMENT", "RAMCOCEM"], "TELECOM": ["TATACOMM"],
    "CHEMICALS": ["FLUOROCHEM", "PIDILITIND", "TATACHEM", "CLEAN", "PRIVISCL"], "AGRI": ["SUMICHEM", "DHANUKA"],
    "CONSUMER": ["ASIANPAINT", "PAGEIND", "BATAINDIA", "DIXON"], "EMS": ["PGEL", "AVALON"],
    "PLATFORMS": ["GROWW", "INFOEDGE", "IRCTC"], "MEDIA": ["TIPSMUSIC", "NETWORK18"],
}

# Short names used to find a company in headlines.
NAMES = {
    "HDFCBANK": "HDFC Bank", "ICICIBANK": "ICICI Bank", "KOTAKBANK": "Kotak", "AXISBANK": "Axis Bank", "INDUSINDBK": "IndusInd",
    "FEDERALBNK": "Federal Bank", "IDFCFIRSTB": "IDFC First", "BANDHANBNK": "Bandhan", "SBIN": "SBI", "BANKBARODA": "Bank of Baroda",
    "PNB": "Punjab National Bank", "CANBK": "Canara Bank", "UNIONBANK": "Union Bank", "INDIANB": "Indian Bank", "BANKINDIA": "Bank of India",
    "BAJFINANCE": "Bajaj Finance", "BAJAJFINSV": "Bajaj Finserv", "SBILIFE": "SBI Life", "HDFCLIFE": "HDFC Life", "HDFCAMC": "HDFC AMC",
    "SHRIRAMFIN": "Shriram Finance", "CHOLAFIN": "Cholamandalam", "ICICIGI": "ICICI Lombard", "JIOFIN": "Jio Financial",
    "ANGELONE": "Angel One", "MUTHOOTFIN": "Muthoot", "TCS": "TCS", "INFY": "Infosys", "HCLTECH": "HCLTech", "WIPRO": "Wipro",
    "TECHM": "Tech Mahindra", "LTIM": "LTIMindtree", "PERSISTENT": "Persistent", "COFORGE": "Coforge", "MPHASIS": "Mphasis",
    "SUNPHARMA": "Sun Pharma", "DRREDDY": "Dr Reddy", "CIPLA": "Cipla", "DIVISLAB": "Divi's", "LUPIN": "Lupin",
    "TORNTPHARM": "Torrent Pharma", "ZYDUSLIFE": "Zydus", "MANKIND": "Mankind", "AUROPHARMA": "Aurobindo",
    "APOLLOHOSP": "Apollo Hospitals", "MAXHEALTH": "Max Healthcare", "FORTIS": "Fortis", "NH": "Narayana", "LALPATHLAB": "Dr Lal",
    "METROPOLIS": "Metropolis", "MEDANTA": "Medanta", "KIMS": "KIMS", "MARUTI": "Maruti", "M&M": "Mahindra", "BAJAJ-AUTO": "Bajaj Auto",
    "EICHERMOT": "Eicher", "TVSMOTOR": "TVS Motor", "HEROMOTOCO": "Hero MotoCorp", "TMPV": "Tata Motors", "MOTHERSON": "Motherson",
    "BOSCHLTD": "Bosch", "SONACOMS": "Sona", "UNOMINDA": "Uno Minda", "HINDUNILVR": "Hindustan Unilever", "ITC": "ITC",
    "NESTLEIND": "Nestle India", "BRITANNIA": "Britannia", "DABUR": "Dabur", "TATACONSUM": "Tata Consumer", "GODREJCP": "Godrej Consumer",
    "MARICO": "Marico", "COLPAL": "Colgate", "VBL": "Varun Beverages", "TATASTEEL": "Tata Steel", "JSWSTEEL": "JSW Steel",
    "HINDALCO": "Hindalco", "VEDL": "Vedanta", "JINDALSTEL": "Jindal Steel", "COALINDIA": "Coal India", "NMDC": "NMDC", "SAIL": "SAIL",
    "NATIONALUM": "Nalco", "RELIANCE": "Reliance", "ONGC": "ONGC", "BPCL": "BPCL", "IOC": "Indian Oil", "GAIL": "GAIL",
    "HINDPETRO": "HPCL", "PETRONET": "Petronet", "OIL": "Oil India", "NTPC": "NTPC", "POWERGRID": "Power Grid", "TATAPOWER": "Tata Power",
    "ADANIGREEN": "Adani Green", "NHPC": "NHPC", "ADANIPOWER": "Adani Power", "JSWENERGY": "JSW Energy", "TORNTPOWER": "Torrent Power",
    "SUZLON": "Suzlon", "IREDA": "IREDA", "LT": "Larsen", "SIEMENS": "Siemens", "ABB": "ABB India", "BHEL": "BHEL", "CUMMINSIND": "Cummins",
    "ADANIPORTS": "Adani Ports", "POLYCAB": "Polycab", "KEI": "KEI Industries", "HAVELLS": "Havells", "THERMAX": "Thermax",
    "HAL": "HAL", "BEL": "Bharat Electronics", "BDL": "Bharat Dynamics", "MAZDOCK": "Mazagon", "COCHINSHIP": "Cochin Shipyard",
    "BEML": "BEML", "DATAPATTNS": "Data Patterns", "SOLARINDS": "Solar Industries", "DLF": "DLF", "GODREJPROP": "Godrej Properties",
    "OBEROIRLTY": "Oberoi Realty", "PRESTIGE": "Prestige", "LODHA": "Lodha", "PHOENIXLTD": "Phoenix Mills", "BRIGADE": "Brigade",
    "ULTRACEMCO": "UltraTech", "SHREECEM": "Shree Cement", "AMBUJACEM": "Ambuja", "ACC": "ACC", "DALBHARAT": "Dalmia",
    "GRASIM": "Grasim", "JKCEMENT": "JK Cement", "RAMCOCEM": "Ramco Cements", "BHARTIARTL": "Airtel", "INDUSTOWER": "Indus Towers",
    "IDEA": "Vodafone Idea", "TATACOMM": "Tata Communications", "PIDILITIND": "Pidilite", "SRF": "SRF", "DEEPAKNTR": "Deepak Nitrite",
    "AARTIIND": "Aarti Industries", "NAVINFLUOR": "Navin Fluorine", "FLUOROCHEM": "Gujarat Fluorochemicals", "TATACHEM": "Tata Chemicals",
    "CLEAN": "Clean Science", "PRIVISCL": "Privi", "PIIND": "PI Industries", "UPL": "UPL", "COROMANDEL": "Coromandel",
    "CHAMBLFERT": "Chambal", "BAYERCROP": "Bayer CropScience", "SUMICHEM": "Sumitomo Chemical", "DHANUKA": "Dhanuka",
    "TITAN": "Titan", "TRENT": "Trent", "DMART": "DMart", "VOLTAS": "Voltas", "ASIANPAINT": "Asian Paints", "PAGEIND": "Page Industries",
    "BATAINDIA": "Bata", "DIXON": "Dixon", "KAYNES": "Kaynes", "AMBER": "Amber Enterprises", "SYRMA": "Syrma", "CGPOWER": "CG Power",
    "PGEL": "PG Electroplast", "AVALON": "Avalon", "ETERNAL": "Zomato", "SWIGGY": "Swiggy", "PAYTM": "Paytm", "NYKAA": "Nykaa",
    "POLICYBZR": "PB Fintech", "GROWW": "Groww", "INFOEDGE": "Info Edge", "IRCTC": "IRCTC", "ZEEL": "Zee Entertainment",
    "SUNTV": "Sun TV", "PVRINOX": "PVR", "NAZARA": "Nazara", "SAREGAMA": "Saregama", "TIPSMUSIC": "Tips", "NETWORK18": "Network18",
}


def sector_stocks(key: str) -> list[str]:
    seen, out = set(), []
    for s in SECTORS[key]["reps"] + EXTRA.get(key, []):
        if s not in seen:
            seen.add(s); out.append(s)
    return out
