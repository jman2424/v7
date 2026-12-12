"""
Container — creates and holds singletons.

Provides:
- Stores (retrieval/*)
- Services (service/*)
- MessageHandler orchestrator; each tenant picks v5/v6/v7 via overrides.json "ai.mode"
"""

from __future__ import annotations
import os
import shutil
import tempfile
from collections import OrderedDict
from dataclasses import InitVar, dataclass, field, replace
from pathlib import Path
from threading import RLock
from typing import Dict, List, Optional

from app.config import Settings

# Retrieval layer
from retrieval.storage import Storage
from retrieval.catalog_store import CatalogStore
from retrieval.policy_store import PolicyStore
from retrieval.geo_store import GeoStore
from retrieval.faq_store import FAQStore
from retrieval.offer_store import OfferStore
from retrieval.synonyms_store import SynonymsStore
from retrieval.overrides_store import OverridesStore

# Services
from service.analytics_service import AnalyticsService
from service.crm_service import CRMService
from service.memory import Memory
from service.rewriter import Rewriter
from service.router import Router
from service.sales_flows import SalesFlows

# Orchestrator
from service.message_handler import MessageHandler
from service import HandlerDeps  # dataclass used by MessageHandler


REPO_ROOT = Path(__file__).resolve().parents[1]


def _bootstrap_persistent_business_data(only: Optional[str] = None) -> None:
    """Seed an empty mounted data directory without overwriting tenant changes.

    ``only`` limits the seed to one bundled tenant. Production passes its own
    starter tenant so bundled demonstration businesses never become live ones.
    """
    raw_data_root = (os.getenv("V7_DATA_DIR") or "").strip()
    if not raw_data_root:
        return

    data_root = Path(raw_data_root).expanduser().resolve()
    target = data_root / "business"
    marker = data_root / ".v7_data_initialized"
    if marker.exists():
        return

    data_root.mkdir(parents=True, exist_ok=True)
    if not target.exists():
        source = REPO_ROOT / "business"
        if not source.is_dir():
            raise RuntimeError("Bundled tenant data is missing")
        staging = Path(tempfile.mkdtemp(prefix=".v7-business-", dir=data_root))
        try:
            if only and (source / only).is_dir():
                shutil.copytree(source / only, staging / "business" / only)
            else:
                shutil.copytree(source, staging / "business")
            os.replace(staging / "business", target)
        finally:
            shutil.rmtree(staging, ignore_errors=True)

    marker.write_text("initialized\n", encoding="utf-8")


# Per worker. Eviction releases retrieval objects, not durable conversation history.
_MAX_WARM_TENANTS = 64


@dataclass
class Container:
    settings: Settings
    # Filled during __post_init__
    handler: Optional[MessageHandler] = None
    _tenant_containers: OrderedDict[str, "Container"] = field(default_factory=OrderedDict, init=False, repr=False)
    _tenant_lock: object = field(default_factory=RLock, init=False, repr=False)

    shared_analytics: InitVar[Optional[AnalyticsService]] = None
    shared_crm: InitVar[Optional[CRMService]] = None

    def __post_init__(self, shared_analytics=None, shared_crm=None):
        # ---------- Retrieval layer ----------
        if os.getenv("V7_STORAGE_BACKEND", "sqlite").strip().lower() != "postgres":
            production = self.settings.ENVIRONMENT == "production" or os.getenv("RENDER") == "true"
            _bootstrap_persistent_business_data(self.settings.BUSINESS_KEY if production else None)
        self.storage = Storage(self.settings.BUSINESS_KEY)
        self.catalog = CatalogStore(self.storage)
        self.policy = PolicyStore(self.storage)
        self.geo = GeoStore(self.storage)
        self.faq = FAQStore(self.storage)
        self.offers = OfferStore(self.storage)
        self.synonyms = SynonymsStore(self.storage)
        self.overrides = OverridesStore(self.storage)
        self.business_profile = self._load_business_profile()
        self.business_name = str(self.business_profile.get("name") or "").strip()

        # ---------- Services ----------
        self.analytics = shared_analytics if shared_analytics is not None else AnalyticsService(self.settings)
        self.crm = shared_crm if shared_crm is not None else CRMService()
        from service.conversation_memory import ConversationMemory
        self.memory = ConversationMemory(self.storage, self.settings.BUSINESS_KEY)
        self.rewriter = Rewriter()
        self.sales = SalesFlows(self.catalog)

        # ---------- Router (with geo prefixes) ----------
        coverage_prefixes: List[str] = []

        # Try common attribute names on GeoStore so you don't hardcode anything
        for attr in ("coverage_prefixes", "prefixes", "all_prefixes"):
            if hasattr(self.geo, attr):
                val = getattr(self.geo, attr) or []
                if isinstance(val, list):
                    coverage_prefixes = val
                break

        self.router = Router(
            synonyms=self.synonyms,
            geo_prefixes=coverage_prefixes,
        )

        # ---------- Message orchestrator ----------
        deps = HandlerDeps(
            rewriter=self.rewriter,
            analytics=self.analytics,
            crm=self.crm,
            memory=self.memory,
            router=self.router,
            catalog=self.catalog,
            policy=self.policy,
            geo=self.geo,
            faq=self.faq,
            offers=self.offers,
            synonyms=self.synonyms,
            overrides=self.overrides,
            business_name=self.business_name,
            business_profile=self.business_profile,
        )

        self.handler = MessageHandler(deps)

    def for_tenant(self, tenant: str) -> "Container":
        """Return an isolated runtime whose stores are bound to one tenant."""
        with self._tenant_lock:
            return self._for_tenant(tenant)

    def _for_tenant(self, tenant: str) -> "Container":
        tenant_key = self.storage.canonical_tenant_key(tenant)
        if tenant_key == self.settings.BUSINESS_KEY:
            return self

        if not self.storage.tenant_exists(tenant_key):
            raise ValueError("unknown_tenant")

        cached = self._tenant_containers.get(tenant_key)
        if cached is not None:
            self._tenant_containers.move_to_end(tenant_key)
            return cached

        tenant_container = Container(replace(self.settings, BUSINESS_KEY=tenant_key),
                                     shared_analytics=self.analytics, shared_crm=self.crm)
        self._tenant_containers[tenant_key] = tenant_container
        if len(self._tenant_containers) > _MAX_WARM_TENANTS:
            self._tenant_containers.popitem(last=False)
        return tenant_container

    def invalidate_tenant(self, tenant: str) -> None:
        """Discard warmed retrieval state after an owner changes tenant data."""
        tenant_key = self.storage.canonical_tenant_key(tenant)
        with self._tenant_lock:
            target = self if tenant_key == self.settings.BUSINESS_KEY else self._tenant_containers.get(tenant_key)
            if target is None:
                return
            memory = target.memory
            target.__post_init__(target.analytics, target.crm)
            target.memory = target.handler.memory = target.handler.deps.memory = memory

    def _load_business_profile(self) -> Dict[str, object]:
        try:
            profile = self.storage.read_json(self.settings.BUSINESS_KEY, "store_info.json")
        except (FileNotFoundError, ValueError):
            return {}
        if not isinstance(profile, dict):
            return {}
        return profile
