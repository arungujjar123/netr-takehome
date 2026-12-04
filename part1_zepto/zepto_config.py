"""Shared configuration for the Part 1 Zepto crawler (stdlib only).

Inputs come from the brief (localities, keywords) and DECISIONS.md (brand D-07,
CSV header D-29). Constant, non-secret app headers were observed during A-01
discovery (see ENDPOINTS.md). Session secrets are NOT here: they come from
part1_zepto/.env (gitignored); see client.load_env().
"""
from pathlib import Path

ROOT = Path(__file__).resolve().parent
RAW_DIR = ROOT / "raw"
OUTPUT_DIR = ROOT / "output"
ENV_PATH = ROOT / ".env"
REQUEST_LOG = RAW_DIR / "_requests.jsonl"

BRAND = "Amul"  # D-07

# slug, text typed into the address search, pincode that must appear in the chosen place
LOCALITIES = [
    ("koramangala", "Koramangala 5th Block 560095", "560095"),
    ("whitefield", "ITPL Main Road Whitefield 560066", "560066"),
    ("yelahanka", "Yelahanka New Town 560064", "560064"),
]
# Display names used in the CSV "locality" column (the brief's wording).
LOCALITY_NAMES = {
    "koramangala": "Koramangala 5th Block, 560095",
    "whitefield": "Whitefield (ITPL Main Road), 560066",
    "yelahanka": "Yelahanka New Town, 560064",
}

KEYWORDS = ["protein bar", "peanut butter", "greek yogurt", "cold coffee", "energy drink",
            "dark chocolate", "muesli", "ice cream", "chips", "paneer"]

# D-29: the brief's column names verbatim.
CSV_HEADER = ["locality", "keyword", "position", "product", "brand", "sponsored", "price",
              "in stock", "units available", "store_id", "crawled_at"]

# Crawl policy (human decision, 2026-12-05): sequential, 1 request per 2-3 s with jitter,
# at most 2 retries on transient errors, stop immediately on a WAF challenge / 403.
DELAY_RANGE_S = (2.0, 3.0)
MAX_RETRIES = 2
RETRY_BACKOFF_S = (5.0, 12.0)
MAX_PAGES = 15  # depth cap; HARs showed 3-10 pages per keyword before hasReachedEnd
TIMEOUT_S = 25

BASE_URL = "https://bff-gateway.zepto.com"
APP_VERSION = "18.3.2"
COMPATIBLE_COMPONENTS = "EXTERNAL_COUPONS,BUNDLE,MULTI_SELLER_ENABLED,ROLLUPS,SCHEDULED_DELIVERY,HOMEPAGE_V2,NEW_ETA_BANNER,VERTICAL_FEED_PRODUCT_GRID,AUTOSUGGESTION_PAGE_ENABLED,AUTOSUGGESTION_PIP,AUTOSUGGESTION_AD_PIP,BOTTOM_NAV_FULL_ICON,COUPON_WIDGET_CART_REVAMP,DELIVERY_UPSELLING_WIDGET,MARKETPLACE_CATEGORY_GRID,NO_PLATFORM_CHECK_ENABLED_V2,SUPER_SAVER:1,SUPERSTORE_V1,PROMO_CASH:0,24X7_ENABLED_V1,TABBED_CAROUSEL_V2,HP_V4_FEED,WIDGET_BASED_ETA,PC_REVAMP_1,NO_COST_EMI_V1,PRE_SEARCH,ITEMISATION_ENABLED,ZEPTO_PASS:5,BACHAT_FOR_ALL,SAMPLING_UPSELL_CAMPAIGN,DISCOUNTED_ADDONS_ENABLED,UPSELL_COUPON_SS:0,ENABLE_FLOATING_CART_BUTTON,FASHION_REVAMP,WIDGET_RESTRUCTURE,MULTITAB_V2,NEW_ROLLUPS_ENABLED,RERANKING_QCL_RELATED_PRODUCTS,PLP_ON_SEARCH,PAAN_BANNER_WIDGETIZED,ROLLUPS_UOM,DYNAMIC_FILTERS,PHARMA_ENABLED,AUTOSUGGESTION_RECIPE_PIP,SEARCH_FILTERS_V1,QUERY_DESCRIPTION_WIDGET,MEDS_WITH_SIMILAR_SALT_WIDGET,SEARCH_RELOOK,FILTER_ATTRIBUTES,LMS_BROWSE,SEARCH_PRODUCT_GRID_V2,FASHION_REVAMP,L3_UNDERSTANDING_LAYOUT,NEW_BILL_INFO,RE_PROMISE_ETA_ORDER_SCREEN_ENABLED,SUPERSTORE_V1,MANUALLY_APPLIED_DELIVERY_FEE_RECEIVABLE,MARKETPLACE_REPLACEMENT,ZEPTO_PASS:5,CART_REDESIGN_ENABLED,SHIPMENT_WIDGETIZATION_ENABLED,TABBED_CAROUSEL_V2,24X7_ENABLED_V1,PROMO_CASH:0,HOMEPAGE_V2,SUPER_SAVER:1,NO_PLATFORM_CHECK_ENABLED_V2,HP_V4_FEED,GIFT_CARD,SCLP_ADD_MONEY,GIFTING_ENABLED,OFSE,WIDGET_BASED_ETA,PC_REVAMP_1,NEW_ETA_BANNER,NO_COST_EMI_V1,ITEMISATION_ENABLED,SWAP_AND_SAVE_ON_CART,WIDGET_RESTRUCTURE,PRICING_CAMPAIGN_ID,BACHAT_FOR_ALL,TABBED_CAROUSEL_V3,MULTITAB_V2,VERTICAL_FEED_PRODUCT_GRID,CART_LMS:2,SAMPLING_UPSELL_CAMPAIGN,DISCOUNTED_ADDONS_ENABLED,UPSELL_COUPON_SS:0,SIZE_EXCHANGE_ENABLED,ENABLE_FLOATING_CART_BUTTON,SAMPLING_V3,HYBRID_CAMPAIGN,"
