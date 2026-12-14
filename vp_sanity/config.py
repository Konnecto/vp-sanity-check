"""Thresholds for every check, in one place.

Values follow the checks table in the "Monthly VP release QA plan" doc. Change them here, never inside a check.
"""

# Check ids, as they appear in the CSV `check` column.
TOP_SITES = "top_sites_relevance"
TOP_QUERIES = "top_queries_relevance"
NON_PUBLISHER_SHARE = "non_publisher_share"
AI_CHANGE = "ai_commission_change"
CONCENTRATION_QUERY = "concentration_query"
CONCENTRATION_PUBLISHER = "concentration_publisher"
MIN_QUERIES = "minimum_queries"
MIN_SESSIONS = "minimum_sessions"
ZERO_VS_LAST_CLICK = "zero_vs_last_click"
TOP_UP = "top_up_rows"
REPEAT_ARTICLES = "repeat_articles"
GAP_HOMEPAGE = "gap_analysis_homepage"
MARKET_SHARE_DOMINANT = "market_share_dominant"
MARKET_SHARE_CLIENT_SWING = "market_share_client_swing"
DATA_MISSING = "data_missing"

# The two bots. Each runs its own checks and publishes its own workbook per priority and month, titled
# "<Mon YYYY> - P<N> <workbook>", into the same priority folder. data_missing belongs to both.
BOT_AI = "ai"
BOT_SANITY = "sanity"
BOTS = {
    BOT_AI: {
        "workbook": "AI commission checks",
        "checks": [AI_CHANGE, CONCENTRATION_PUBLISHER, MIN_SESSIONS, ZERO_VS_LAST_CLICK, DATA_MISSING],
    },
    BOT_SANITY: {
        "workbook": "sanity checks",
        "checks": [
            TOP_SITES,
            TOP_QUERIES,
            NON_PUBLISHER_SHARE,
            CONCENTRATION_QUERY,
            MIN_QUERIES,
            TOP_UP,
            REPEAT_ARTICLES,
            GAP_HOMEPAGE,
            MARKET_SHARE_DOMINANT,
            MARKET_SHARE_CLIENT_SWING,
            DATA_MISSING,
        ],
    },
}

# How many sites and queries the relevance review (done by the agent, not the script) reads.
TOP_SITES_N = None  # None: every site in the report (the Benchmark's "All websites" tab), not only the top ones
TOP_QUERIES_N = 30
ARTICLES_PER_SITE_N = 10  # a top site's articles shown to the agent, most credited first
QUERIES_PER_ARTICLE_N = 5  # queries that led to an article, most sessions first
ARTICLES_PER_QUERY_N = 5  # articles a top query led to, most sessions first

# Review statuses Ori and Ayelet set in each report's Status column. New rows start as the first.
STATUSES = ["TO DO", "IN PROGRESS", "FIXED", "APPROVED"]

# Publishers' share of credit moving by this many percentage points month over month.
NON_PUBLISHER_SHARE_PP = 0.20

# AI commissions: both must hold to flag.
AI_CHANGE_PCT = 0.30
AI_CHANGE_ABS = 1000

# Concentration of the client's AI commissions.
CONCENTRATION_QUERY_SHARE = 0.40  # one query's share of the client's attributed sessions
CONCENTRATION_PUBLISHER_SHARE = 0.50  # one publisher's share of AI commissions

# Fragility.
MIN_QUERIES_COUNT = 15  # flag below this many surviving queries
MIN_SESSIONS_COUNT = 3  # flag when the client's AI rests on this many sessions or fewer

# Zero-click vs last-click: a publisher's AI / last-click ratio above this many times the use case's median ratio.
# Publishers with AI commissions and 0 last-click are always flagged. Fewer ratios than the minimum: no median test.
ZERO_VS_LAST_CLICK_MEDIAN_MULTIPLE = 3.0
ZERO_VS_LAST_CLICK_MIN_PUBLISHERS = 3

# Repeat articles: share of the top N gap articles that were also in last month's report.
REPEAT_ARTICLES_TOP_N = 20
REPEAT_ARTICLES_SHARE = 0.50

# Gap analysis rows whose article is a site's homepage, not an article. A path made only of these segments (any
# case) still counts as the homepage: a locale (en, en-us, de_de) or one of GAP_HOMEPAGE_SEGMENTS.
GAP_HOMEPAGE_SEGMENTS = {"index.html", "index.htm", "index.php", "home", "homepage"}

# Market share.
MARKET_SHARE_DOMINANT_SHARE = 0.70
MARKET_SHARE_CLIENT_RELATIVE_CHANGE = 0.50

# Mirrors Backstage: periods from this label on use the v2 AI commission formula.
V2_FROM_PERIOD = "2026-08-01"
MIN_AI_CONVERSIONS = 1

# Use cases whose AI checks cover only some of their brands: use case id -> the brands to check. Without an entry,
# every brand billed separately (multi_client_brands) is checked. "Rue La La & Gilt": only Rue La La's AI is checked.
BILLED_CLIENTS = {
    "68e7a2b4fda4f53e4a3d018c": ["Rue La La"],
}

# Google Drive: where the agent publishes one Google Sheet per use case, inside the priority's subfolder.
DRIVE_ROOT_FOLDER = "1mFXVsuM31j2107s12d1rnd85LFUz1F1L"  # "VP Sanity Checks"
DRIVE_PRIORITY_FOLDERS = {
    "P0": "18pnfC48OhJFM_w61ry4CJcqZ4L_0rMgW",
    "P1": "1k96Gk10f7GQHeN_3nowj7a6ydH6i_UAo",
    "P2": "1f0pf1BQpB-wx-CawsQOma1LkCBXueW1X",
    "P3": "1XTTbjDSKvWlEayMxH6SW5ZxH4o-j4haz",
    "P4": "1qKdRitB95VWw8An6zVf0m9KHXf4aDZru",
}

# The one connection string the agent uses, from the .env file. Staging only: the agent never connects to prod.
ENV_STAGING = "MONGO_TITAN_STAGING_CONNECTION_STRING"
