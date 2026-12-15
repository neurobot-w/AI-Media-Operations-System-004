from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import IntelligenceSchedule, NicheCategory, NicheConfiguration, ScoringConfiguration


@dataclass(frozen=True, slots=True)
class TaxonomyItem:
    slug: str
    name: str
    category_type: str
    parent_slug: str | None
    description: str
    keywords: tuple[str, ...]
    evergreen_potential: float | None
    emerging: bool = False


TAXONOMY: tuple[TaxonomyItem, ...] = (
    TaxonomyItem(
        "history",
        "History",
        "main",
        None,
        "Historical events, systems, people and change.",
        ("history", "historical", "civilisation", "empire"),
        88,
    ),
    TaxonomyItem(
        "geopolitics",
        "Geopolitics",
        "main",
        None,
        "Power, territory, strategic resources and international relations.",
        ("geopolitics", "international relations", "power", "borders"),
        72,
        True,
    ),
    TaxonomyItem(
        "world-affairs",
        "World Affairs",
        "main",
        None,
        "International political and economic developments in context.",
        ("world affairs", "international", "global", "diplomacy"),
        68,
        True,
    ),
    TaxonomyItem(
        "educational-documentaries",
        "Educational Documentaries",
        "main",
        None,
        "Explanatory documentary subjects and historical systems.",
        ("education", "explainer", "documentary"),
        90,
    ),
    TaxonomyItem(
        "ancient-civilisations",
        "Ancient civilisations",
        "subcategory",
        "history",
        "Origins, institutions and material cultures of ancient societies.",
        ("ancient", "civilisation", "archaeology", "mesopotamia", "egypt", "rome"),
        96,
    ),
    TaxonomyItem(
        "empires-kingdoms",
        "Empires and kingdoms",
        "subcategory",
        "history",
        "The rise, administration and transformation of empires and kingdoms.",
        ("empire", "kingdom", "dynasty", "imperial"),
        92,
    ),
    TaxonomyItem(
        "historical-wars",
        "Historical wars and conflicts",
        "subcategory",
        "history",
        "Causes, conduct and consequences of historical conflicts.",
        ("war", "conflict", "battle", "military history"),
        88,
    ),
    TaxonomyItem(
        "historical-leaders",
        "Historical leaders",
        "subcategory",
        "history",
        "Leadership decisions and their historical contexts.",
        ("leader", "ruler", "president", "monarch"),
        80,
    ),
    TaxonomyItem(
        "revolutions",
        "Revolutions",
        "subcategory",
        "history",
        "Political, social and economic revolutions.",
        ("revolution", "uprising", "independence"),
        90,
    ),
    TaxonomyItem(
        "colonialism-decolonisation",
        "Colonialism and decolonisation",
        "subcategory",
        "history",
        "Colonial systems, resistance and post-colonial transitions.",
        ("colonialism", "decolonisation", "colonial", "independence"),
        92,
    ),
    TaxonomyItem(
        "economic-history",
        "Economic history",
        "subcategory",
        "history",
        "The institutions, resources and systems shaping economies over time.",
        ("economic history", "trade", "currency", "industrialisation"),
        88,
    ),
    TaxonomyItem(
        "evidence-based-mysteries",
        "Historical mysteries supported by credible evidence",
        "subcategory",
        "history",
        "Open historical questions investigated through available evidence.",
        ("historical mystery", "archive", "evidence"),
        76,
    ),
    TaxonomyItem(
        "origins-of-nations",
        "The origins of nations",
        "subcategory",
        "history",
        "Formation of states, borders, identities and institutions.",
        ("nation", "state formation", "borders", "independence"),
        92,
    ),
    TaxonomyItem(
        "historical-turning-points",
        "Historical turning points",
        "subcategory",
        "history",
        "Events and decisions that redirected historical development.",
        ("turning point", "consequence", "historical change"),
        90,
    ),
    TaxonomyItem(
        "power-dynamics",
        "International power dynamics",
        "subcategory",
        "geopolitics",
        "How states and institutions acquire, exercise and contest influence.",
        ("power", "influence", "strategy", "great powers"),
        80,
        True,
    ),
    TaxonomyItem(
        "borders-disputes",
        "Borders and territorial disputes",
        "subcategory",
        "geopolitics",
        "Historical and contemporary disputes over territory and borders.",
        ("border", "territory", "dispute", "boundary"),
        82,
        True,
    ),
    TaxonomyItem(
        "global-alliances",
        "Global alliances",
        "subcategory",
        "geopolitics",
        "Alliance systems, security arrangements and their evolution.",
        ("alliance", "treaty", "security", "coalition"),
        78,
    ),
    TaxonomyItem(
        "strategic-regions",
        "Strategic regions",
        "subcategory",
        "geopolitics",
        "Regions whose geography or resources shape international strategy.",
        ("strategic region", "chokepoint", "strait", "corridor"),
        86,
        True,
    ),
    TaxonomyItem(
        "international-relations",
        "International relations",
        "subcategory",
        "geopolitics",
        "Diplomacy, institutions and relations among political actors.",
        ("diplomacy", "international relations", "foreign policy"),
        80,
        True,
    ),
    TaxonomyItem(
        "resource-competition",
        "Resource competition",
        "subcategory",
        "geopolitics",
        "Competition around energy, water, minerals and other resources.",
        ("energy", "water", "minerals", "resources"),
        84,
        True,
    ),
    TaxonomyItem(
        "trade-routes",
        "Global trade routes",
        "subcategory",
        "geopolitics",
        "Maritime and land routes connecting economies and regions.",
        ("trade route", "shipping", "canal", "maritime"),
        92,
    ),
    TaxonomyItem(
        "military-diplomatic-developments",
        "Military and diplomatic developments",
        "subcategory",
        "geopolitics",
        "Publicly documented security and diplomatic developments in context.",
        ("military", "diplomacy", "security", "negotiation"),
        64,
        True,
    ),
    TaxonomyItem(
        "current-international-developments",
        "Current international developments",
        "subcategory",
        "world-affairs",
        "Current events considered with context and competing claims attributed.",
        ("current events", "international", "diplomacy"),
        40,
        True,
    ),
    TaxonomyItem(
        "institutions",
        "International institutions",
        "subcategory",
        "world-affairs",
        "Origins, mandates and influence of international institutions.",
        ("united nations", "institution", "international organisation"),
        86,
    ),
    TaxonomyItem(
        "regional-developments",
        "Regional developments",
        "subcategory",
        "world-affairs",
        "Political and economic developments across world regions.",
        ("region", "regional", "africa", "asia", "europe"),
        70,
        True,
    ),
    TaxonomyItem(
        "global-economics",
        "Global economic developments",
        "subcategory",
        "world-affairs",
        "International economic shifts and their historical context.",
        ("economy", "trade", "debt", "finance"),
        70,
        True,
    ),
    TaxonomyItem(
        "political-history",
        "Political history",
        "subcategory",
        "world-affairs",
        "The historical development of political institutions and movements.",
        ("politics", "political history", "government"),
        86,
    ),
    TaxonomyItem(
        "energy-resources",
        "Energy and strategic resources",
        "subcategory",
        "world-affairs",
        "The role of energy and strategic resources in world affairs.",
        ("energy", "oil", "gas", "minerals"),
        78,
        True,
    ),
    TaxonomyItem(
        "nation-development",
        "How nations developed",
        "subcategory",
        "educational-documentaries",
        "Explanations of state formation and institutional change.",
        ("nation", "development", "state"),
        90,
    ),
    TaxonomyItem(
        "institution-origins",
        "How institutions emerged",
        "subcategory",
        "educational-documentaries",
        "Origins and evolution of institutions and governance systems.",
        ("institution", "governance", "law"),
        90,
    ),
    TaxonomyItem(
        "historical-systems",
        "How historical systems operated",
        "subcategory",
        "educational-documentaries",
        "Clear explanations of historical systems and their consequences.",
        ("system", "administration", "economy"),
        88,
    ),
    TaxonomyItem(
        "past-present-connections",
        "Connections between history and modern affairs",
        "subcategory",
        "educational-documentaries",
        "Evidence-led connections between earlier events and current affairs.",
        ("history", "modern", "continuity", "legacy"),
        92,
    ),
)

DEFAULT_WEIGHTS: dict[str, float] = {
    "audience_demand": 20.0,
    "niche_relevance": 20.0,
    "competitive_opportunity": 20.0,
    "timeliness": 10.0,
    "evergreen_value": 10.0,
    "originality": 10.0,
    "feasibility": 10.0,
}


async def seed_defaults(session: AsyncSession) -> None:
    existing = set((await session.scalars(select(NicheCategory.slug))).all())
    pending_ids = {item.slug: uuid.uuid4() for item in TAXONOMY if item.slug not in existing}
    all_ids = {slug: value for slug, value in pending_ids.items()}
    existing_rows = (await session.scalars(select(NicheCategory))).all()
    all_ids.update({row.slug: row.id for row in existing_rows})
    for item in TAXONOMY:
        if item.slug in existing:
            continue
        session.add(
            NicheCategory(
                id=pending_ids[item.slug],
                slug=item.slug,
                name=item.name,
                category_type=item.category_type,
                parent_id=all_ids.get(item.parent_slug) if item.parent_slug else None,
                description=item.description,
                keywords=list(item.keywords),
                evergreen_potential=item.evergreen_potential,
                emerging=item.emerging,
                enabled=True,
            )
        )

    if await session.get(NicheConfiguration, "default") is None:
        session.add(NicheConfiguration(config_key="default"))
    if await session.get(ScoringConfiguration, "default") is None:
        session.add(ScoringConfiguration(config_key="default", weights=DEFAULT_WEIGHTS.copy()))
    schedules = set((await session.scalars(select(IntelligenceSchedule.schedule_type))).all())
    if "discovery" not in schedules:
        session.add(IntelligenceSchedule(schedule_type="discovery", interval_seconds=86400))
    if "competitor_refresh" not in schedules:
        session.add(
            IntelligenceSchedule(schedule_type="competitor_refresh", interval_seconds=604800)
        )


def taxonomy_payload(row: NicheCategory, parent_slug: str | None = None) -> dict[str, Any]:
    return {
        "id": str(row.id),
        "slug": row.slug,
        "name": row.name,
        "category_type": row.category_type,
        "parent_slug": parent_slug,
        "description": row.description,
        "keywords": list(row.keywords or []),
        "evergreen_potential": row.evergreen_potential,
        "emerging": row.emerging,
        "enabled": row.enabled,
    }
