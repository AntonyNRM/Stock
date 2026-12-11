"""Who is linked to whom: suppliers, customers, parent companies, partners, peers and cost drivers.

Edge (src, dst, type, strength 0..1, sign, note) means "news about src moves dst":
  supplier   src supplies dst      -> dst's health drives src (customer trouble hurts the supplier)
  parent     src owns / controls dst
  drives     src's news moves dst in one direction (e.g. JLR results drive Tata Motors)
  partner    two-way business link (alliances, cloud partners)
  peer       same business; sector-wide problems spread
  input_cost src is a raw material for dst (src price up = bad for dst, sign -1)
  regulator  src's decisions hit dst
Built-in links below; the Claude analyst adds more for stocks that have none (saved in the database).
"""
from __future__ import annotations

# Global companies and outside drivers we follow in the news. key -> (display name, news search, aliases)
ENTITIES: dict[str, tuple[str, str, list[str]]] = {
    "G:MSFT": ("Microsoft", "Microsoft earnings OR Microsoft cloud OR Microsoft AI", ["Microsoft"]),
    "G:NVIDIA": ("Nvidia", "Nvidia", ["Nvidia"]),
    "G:ACCENTURE": ("Accenture (IT bellwether)", "Accenture results outlook", ["Accenture"]),
    "G:USBANKS": ("US banks (big IT clients)", "US banks earnings technology spending", ["JPMorgan", "Citigroup", "Wells Fargo"]),
    "G:SUZUKI": ("Suzuki Motor (Japan)", "Suzuki Motor Corporation", ["Suzuki Motor"]),
    "G:SUMITOMO": ("Sumitomo Wiring Systems", "Sumitomo Electric wiring", ["Sumitomo"]),
    "G:JLR": ("Jaguar Land Rover", "Jaguar Land Rover", ["Jaguar Land Rover", "JLR"]),
    "G:EVSALES": ("Global EV sales", "global electric vehicle sales demand", ["electric vehicle sales", "EV sales"]),
    "G:UNILEVER": ("Unilever (UK parent)", "Unilever results", ["Unilever"]),
    "G:NESTLE": ("Nestle SA (Swiss parent)", "Nestle SA results", ["Nestle SA"]),
    "G:SIEMENSAG": ("Siemens AG (German parent)", "Siemens AG", ["Siemens AG"]),
    "G:ABBLTD": ("ABB Ltd (Swiss parent)", "ABB Ltd results", ["ABB Ltd"]),
    "G:SAMSUNG": ("Samsung", "Samsung India manufacturing", ["Samsung"]),
    "G:GE": ("GE Aerospace (engine supplier)", "GE Aerospace engines HAL Tejas", ["GE Aerospace"]),
    "G:USFDA": ("US FDA (drug regulator)", "USFDA India pharma warning letter inspection", ["USFDA", "US FDA"]),
    "G:FRAGRANCE": ("Global fragrance houses", "Givaudan Firmenich IFF results", ["Givaudan", "Firmenich", "IFF"]),
    "G:AGROMNC": ("Global agrochemical companies", "Bayer Syngenta BASF agrochemical demand", ["Syngenta", "BASF"]),
    "G:RAILWAYS": ("Indian Railways (Kavach orders)", "Indian Railways Kavach order", ["Kavach", "Indian Railways"]),
    "G:SEBIFNO": ("SEBI rules on F&O / broking", "SEBI F&O rules brokers", ["SEBI"]),
    "G:CHINA": ("China economy", "China economy stimulus demand", ["China economy", "China's economy"]),
    "G:FED": ("US Federal Reserve", "US Federal Reserve interest rates", ["Federal Reserve", "Fed"]),
}

R = [
    # IT services: Microsoft cloud/AI partners, US bank clients, global bellwether
    *[("G:MSFT", s, "partner", .4, 1, "Microsoft cloud / AI partner") for s in ("TCS", "INFY", "HCLTECH", "WIPRO", "TECHM", "LTIM")],
    *[(s, "G:USBANKS", "supplier", .5, 1, "big US banks are major clients") for s in ("TCS", "INFY", "HCLTECH", "WIPRO", "TECHM", "LTIM")],
    *[("G:ACCENTURE", s, "peer", .4, 1, "Accenture's outlook signals IT demand") for s in ("TCS", "INFY", "HCLTECH", "WIPRO", "TECHM", "LTIM")],
    ("TCS", "ITBEES", "drives", .6, 1, "large weight in the IT ETF"), ("INFY", "ITBEES", "drives", .5, 1, "large weight in the IT ETF"),
    ("HCLTECH", "ITBEES", "drives", .3, 1, "in the IT ETF"),
    # Autos and auto parts
    ("G:SUZUKI", "MARUTI", "parent", .7, 1, "Suzuki owns ~58% of Maruti"),
    ("G:SUMITOMO", "MSUMI", "parent", .6, 1, "Sumitomo is the joint-venture parent"),
    ("MSUMI", "MARUTI", "supplier", .6, 1, "wiring harnesses for Maruti cars"),
    ("MSUMI", "M&M", "supplier", .3, 1, "wiring harnesses"),
    ("MOTHERSON", "MARUTI", "supplier", .4, 1, "mirrors, bumpers, harnesses"),
    ("MOTHERSON", "G:JLR", "supplier", .4, 1, "major supplier to JLR"),
    ("G:JLR", "TMPV", "drives", .8, 1, "JLR earns most of Tata Motors' profit"),
    ("G:JLR", "TATAMOTORS", "drives", .8, 1, "JLR earns most of Tata Motors' profit"),
    ("SONACOMS", "G:EVSALES", "supplier", .5, 1, "EV drivelines and motors for global EV makers"),
    *[("LGBBROSLTD", s, "supplier", .4, 1, "chains and sprockets for two-wheelers") for s in ("HEROMOTOCO", "BAJAJ-AUTO", "TVSMOTOR")],
    # Power, coal, oil
    ("COALINDIA", "NTPC", "supplier", .6, 1, "main coal supplier to NTPC"),
    ("BHEL", "NTPC", "supplier", .5, 1, "boilers and turbines"),
    ("NTPC", "POWERGRID", "peer", .3, 1, "power sector"),
    ("ONGC", "IOC", "supplier", .3, 1, "crude supply"), ("ONGC", "BPCL", "supplier", .3, 1, "crude supply"),
    ("CRUDEOIL", "ONGC", "drives", .5, 1, "higher crude = higher ONGC earnings"),
    ("CRUDEOIL", "ASIANPAINT", "input_cost", .5, -1, "paint raw materials are crude-linked"),
    ("CRUDEOIL", "PIDILITIND", "input_cost", .4, -1, "VAM (adhesive raw material) is crude-linked"),
    ("CRUDEOIL", "INDIGO", "input_cost", .5, -1, "jet fuel is the biggest cost"),
    # Metals and commodities
    ("G:CHINA", "COPPER", "drives", .5, 1, "China buys about half the world's copper"),
    ("G:CHINA", "ALUMINIUM", "drives", .4, 1, "China demand and supply"),
    ("G:CHINA", "TATASTEEL", "drives", .3, 1, "Chinese steel demand and exports"),
    ("G:CHINA", "JSWSTEEL", "drives", .3, 1, "Chinese steel demand and exports"),
    ("ALUMINIUM", "HINDALCO", "drives", .5, 1, "aluminium price drives earnings"),
    ("COPPER", "HINDALCO", "drives", .3, 1, "copper business"), ("ALUMINIUM", "VEDL", "drives", .4, 1, "aluminium price"),
    ("G:FED", "GOLD", "drives", .4, 1, "rate cuts usually lift gold"), ("G:FED", "SILVER", "drives", .3, 1, "rate cuts usually lift silver"),
    # Parents of Indian listed subsidiaries
    ("G:UNILEVER", "HINDUNILVR", "parent", .5, 1, "Unilever owns ~62%"),
    ("G:NESTLE", "NESTLEIND", "parent", .5, 1, "Nestle SA owns ~63%"),
    ("G:SIEMENSAG", "SIEMENS", "parent", .5, 1, "Siemens AG owns 75%"),
    ("G:ABBLTD", "ABB", "parent", .5, 1, "ABB Ltd owns 75%"),
    ("BAJAJFINSV", "BAJFINANCE", "parent", .5, 1, "Bajaj Finserv owns ~51%"),
    ("GRASIM", "ULTRACEMCO", "parent", .5, 1, "Grasim owns ~57%"),
    ("ADANIENT", "ADANIPORTS", "peer", .4, 1, "Adani group news spreads across group stocks"),
    ("ADANIENT", "ADANIGREEN", "peer", .4, 1, "Adani group news spreads across group stocks"),
    ("RELIANCE", "JIOFIN", "peer", .3, 1, "Reliance group"),
    # Pharma regulator
    *[("G:USFDA", s, "regulator", .4, 1, "US FDA inspections and approvals") for s in ("SUNPHARMA", "DRREDDY", "CIPLA", "LUPIN", "DIVISLAB")],
    # Chemicals and agro
    ("PRIVISCL", "G:FRAGRANCE", "supplier", .5, 1, "aroma chemicals for global fragrance houses"),
    ("FLUOROCHEM", "G:EVSALES", "supplier", .3, 1, "battery chemicals"),
    ("FLUOROCHEM", "SRF", "peer", .4, 1, "fluorochemicals"), ("FLUOROCHEM", "NAVINFLUOR", "peer", .4, 1, "fluorochemicals"),
    ("PIIND", "G:AGROMNC", "supplier", .5, 1, "contract manufacturing for global agrochemical companies"),
    ("PIIND", "UPL", "peer", .3, 1, "agrochemicals"),
    # Defence and rail
    ("BEL", "HAL", "supplier", .5, 1, "avionics and radars for HAL aircraft"),
    ("G:GE", "HAL", "supplier", .5, 1, "GE engine delays hold up Tejas deliveries"),
    ("MAZDOCK", "COCHINSHIP", "peer", .4, 1, "shipbuilding"),
    ("HBLENGINE", "G:RAILWAYS", "supplier", .5, 1, "Kavach train-safety systems for Indian Railways"),
    ("HBLENGINE", "BEL", "peer", .3, 1, "defence electronics"),
    # Banks, brokers, telecom, EMS, consumer
    *[(a, b, "peer", .3, 1, "private banks") for a, b in (("HDFCBANK", "ICICIBANK"), ("ICICIBANK", "KOTAKBANK"), ("KOTAKBANK", "AXISBANK"))],
    *[(a, b, "peer", .3, 1, "PSU banks") for a, b in (("SBIN", "BANKBARODA"), ("SBIN", "PNB"))],
    ("G:SEBIFNO", "GROWW", "regulator", .5, 1, "broking rules decide trading volumes"),
    ("G:SEBIFNO", "ANGELONE", "regulator", .5, 1, "broking rules decide trading volumes"),
    ("GROWW", "ANGELONE", "peer", .4, 1, "brokers"),
    ("INDUSTOWER", "BHARTIARTL", "supplier", .5, 1, "Airtel rents its towers"),
    ("INDUSTOWER", "IDEA", "supplier", .5, 1, "Vodafone Idea rents its towers; its dues matter"),
    ("DIXON", "G:SAMSUNG", "supplier", .4, 1, "contract manufacturing"),
    ("TILAK", "RADICO", "peer", .3, 1, "liquor"), ("TILAK", "UNITDSPR", "peer", .3, 1, "liquor"),
    ("ASIANPAINT", "PIDILITIND", "peer", .2, 1, "home improvement"),
]

# How much news about the OTHER end of an edge moves this stock, by edge type and direction.
#   forward = effect of src news on dst;  backward = effect of dst news on src
FACTOR = {
    "supplier": (0.4, 0.8),     # a supplier's trouble hurts the customer a bit; a customer's trouble hurts the supplier a lot
    "parent": (0.7, 0.3),
    "drives": (1.0, 0.0),
    "partner": (0.6, 0.4),
    "peer": (1.0, 1.0),
    "input_cost": (1.0, 0.0),
    "regulator": (1.0, 0.0),
}

TYPE_WORDS = {
    ("supplier", "fwd"): "supplier", ("supplier", "back"): "customer",
    ("parent", "fwd"): "parent company", ("parent", "back"): "subsidiary",
    ("drives", "fwd"): "driver", ("partner", "fwd"): "partner", ("partner", "back"): "partner",
    ("peer", "fwd"): "peer", ("peer", "back"): "peer", ("input_cost", "fwd"): "raw-material cost",
    ("regulator", "fwd"): "regulator",
}
