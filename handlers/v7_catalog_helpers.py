"""Pure catalog projection, filtering, query-building, and alternative-ranking helpers for V7."""
from __future__ import annotations

import math
from typing import Any, Callable, Dict, List, Optional, Tuple


def public_product_facts(item: Dict[str, Any], currency: str) -> Dict[str, Any]:
    """Project bounded customer facts without exposing arbitrary nested metadata."""
    fields = ("sku", "name", "description", "price", "unit", "stock", "url")
    facts: Dict[str, Any] = {
        key: value[:1500] if isinstance(value, str) else value
        for key in fields
        if isinstance((value := item.get(key)), (str, int, float, bool))
        and (type(value) is not float or math.isfinite(value))
    }
    facts["currency"] = currency

    # A missing flag is unknown. A known zero quantity cannot be advertised as
    # in stock, even if an older boolean flag still says otherwise.
    in_stock = item.get("in_stock")
    facts["in_stock"] = in_stock if type(in_stock) is bool else None
    quantity = item.get("stock_quantity")
    if isinstance(quantity, (int, float)) and not isinstance(quantity, bool) and 0 <= quantity <= 1_000_000_000 and math.isfinite(quantity):
        facts["stock_quantity"] = quantity
        if quantity == 0:
            facts["in_stock"] = False

    def text(value: Any, maximum: int) -> str:
        return " ".join(value.split())[:maximum] if isinstance(value, str) else ""

    tags = item.get("tags")
    if isinstance(tags, list):
        facts["tags"] = list(dict.fromkeys(tag for value in tags[:40] if (tag := text(value, 80))))[:20]
    options = item.get("options")
    if isinstance(options, list):
        public_options = []
        for option in options[:40]:
            if (not isinstance(option, dict) or option.get("public") is False
                    or option.get("active") is False):
                continue
            name, value = text(option.get("name"), 80), text(option.get("value"), 160)
            if name and value:
                public_options.append({"name": name, "value": value})
            if len(public_options) == 20:
                break
        facts["options"] = public_options
    return facts


def in_stock_alternatives(catalog: Any, unavailable_item: Dict[str, Any], *, limit: int = 3) -> List[Dict[str, Any]]:
    """Return related, tenant-catalog alternatives only when they are in stock."""
    if not catalog:
        return []

    unavailable_sku = str(unavailable_item.get("sku") or "").strip()
    category_id = str(unavailable_item.get("_category_id") or "").strip()
    unavailable_tags = {
        str(tag).strip().lower()
        for tag in (unavailable_item.get("_norm_tags") or unavailable_item.get("tags") or [])
        if str(tag).strip()
    }
    raw_unavail_price = unavailable_item.get("price")
    try:
        unavailable_price: Optional[float] = float(raw_unavail_price) if raw_unavail_price is not None else None
    except (TypeError, ValueError):
        unavailable_price = None

    try:
        candidates = catalog.list_all_items()
    except Exception:
        return []

    same_category: List[Dict[str, Any]] = []
    shared_tag_matches: List[Dict[str, Any]] = []
    for item in candidates:
        if not isinstance(item, dict):
            continue
        if str(item.get("sku") or "").strip() == unavailable_sku or item.get("in_stock") is not True:
            continue

        item_category = str(item.get("_category_id") or "").strip()
        item_tags = {
            str(tag).strip().lower()
            for tag in (item.get("_norm_tags") or item.get("tags") or [])
            if str(tag).strip()
        }
        if category_id and item_category == category_id:
            same_category.append(item)
        elif unavailable_tags.intersection(item_tags):
            shared_tag_matches.append(item)

    related = same_category or shared_tag_matches

    def rank(item: Dict[str, Any]) -> Tuple[int, float, str]:
        item_tags = {
            str(tag).strip().lower()
            for tag in (item.get("_norm_tags") or item.get("tags") or [])
            if str(tag).strip()
        }
        shared_tags = len(unavailable_tags.intersection(item_tags))
        raw_item_price = item.get("price")
        try:
            item_price = float(raw_item_price) if raw_item_price is not None else (unavailable_price if unavailable_price is not None else 0.0)
        except (TypeError, ValueError):
            item_price = unavailable_price if unavailable_price is not None else 0.0
        price_gap = abs(item_price - unavailable_price) if unavailable_price is not None else 0.0
        return (-shared_tags, price_gap, str(item.get("name") or "").casefold())

    return sorted(related, key=rank)[:limit]


def post_filter_items(items: List[Dict[str, Any]], meta: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Apply optional price ceiling and sort order to matched catalog items."""
    meta = meta or {}
    max_price = meta.get("max_price")
    sort = meta.get("sort")

    cleaned: List[Dict[str, Any]] = [it for it in (items or []) if isinstance(it, dict)]

    if isinstance(max_price, (int, float)):
        tmp: List[Dict[str, Any]] = []
        for it in cleaned:
            p = it.get("price")
            try:
                p_val = float(p) if p is not None else None
            except Exception:
                p_val = None
            if p_val is None or p_val <= float(max_price):
                tmp.append(it)
        cleaned = tmp

    if sort in {"price_asc", "price_desc"}:
        def price_key(x: Dict[str, Any]) -> Tuple[bool, float]:
            # An item without a price goes last in both directions.
            raw_p = x.get("price")
            try:
                value = float(raw_p) if raw_p is not None else None
            except Exception:
                value = None
            return value is None, (0.0 if value is None else -value if sort == "price_desc" else value)
        cleaned.sort(key=price_key)

    return cleaned


def build_search_query(
    user_text: str,
    category: Optional[str],
    product_name: Optional[str],
    meta: Dict[str, Any],
    normalize_text: Callable[[str], str],
) -> Tuple[str, List[str]]:
    """Construct normalized catalog search query and deduplicated tag list."""
    tags: List[str] = []
    meta = meta or {}
    meta_tags = meta.get("search_tags") or []
    if isinstance(meta_tags, str):
        meta_tags = [meta_tags]

    for t in meta_tags:
        t = str(t).strip().lower()
        if t and t not in tags:
            tags.append(t)

    if product_name:
        query = str(product_name).strip()
    elif category:
        query = str(category).strip().replace("_", " ")
    else:
        query = (user_text or "").strip()

    q_norm = normalize_text(query)
    if q_norm and len(q_norm.split()) <= 2:
        for x in q_norm.split():
            if x and x not in tags:
                tags.append(x)

    if not category and not product_name and tags:
        query = " ".join(tags)

    query = normalize_text(query)
    return (query or "").strip(), tags
