# ruff: noqa: E501
"""Switchable niche presets.

A preset bundles everything the pipeline needs to adapt to a niche: audience,
taxonomy, research query templates (evergreen + "hot right now"), the hooks
that work in that niche, and a light editing-style hint. The narrator voice is
deliberately NOT part of a preset: it stays the same across niches.

Any free-text niche (``custom``) gets a generated preset from the same
generic templates, so the user is never limited to the built-in list.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

DEFAULT_PRESET_SLUG = "history-documentaries"
CUSTOM_PREFIX = "custom-"

# Generic hot/evergreen templates; "{x}" is a category or niche name.
GENERIC_HOT_TEMPLATES: tuple[str, ...] = (
    "{x} biggest news this week [news:7]",
    "{x} controversy everyone is talking about [news:14]",
    "{x} breaking story [news:3]",
)
GENERIC_EVERGREEN_TEMPLATES: tuple[str, ...] = (
    "{x} untold story",
    "{x} what really happened explained",
    "{x} mistakes secrets nobody talks about",
)


@dataclass(frozen=True, slots=True)
class NichePreset:
    slug: str
    name: str
    emoji: str
    audience: str
    tagline: str
    subcategories: tuple[tuple[str, tuple[str, ...]], ...]
    hot_templates: tuple[str, ...] = GENERIC_HOT_TEMPLATES
    evergreen_templates: tuple[str, ...] = GENERIC_EVERGREEN_TEMPLATES
    content_format: str = "video"
    hook_style: str = "Open on the single most surprising, specific fact, then promise the payoff."
    editing_style: str = "Fast, punchy cuts with bold captions; narrator voice unchanged."
    default_keywords: tuple[str, ...] = field(default_factory=tuple)

    @property
    def main_slug(self) -> str:
        return f"{self.slug}-main"


def _sub(name: str, *keywords: str) -> tuple[str, tuple[str, ...]]:
    return name, keywords


PRESETS: tuple[NichePreset, ...] = (
    NichePreset(
        slug=DEFAULT_PRESET_SLUG,
        name="History & Documentaries",
        emoji="🏛️",
        audience="Curious adults interested in history, geopolitics and world affairs",
        tagline="Evidence-led stories from the past and the world today.",
        subcategories=(),  # uses the built-in taxonomy
        hot_templates=(
            "{x} latest developments [news:7]",
            "{x} new discovery or revelation [news:30]",
            "{x} anniversary this month [news:30]",
        ),
        evergreen_templates=(
            "historical context documentary {x}",
            "{x} untold story explained",
            "{x} the decision that changed everything",
        ),
        content_format="documentary",
        hook_style="Open with the one decision, secret or number that makes the viewer need the answer.",
        editing_style="Cinematic archival pacing, slow push-ins, map graphics, restrained music.",
    ),
    NichePreset(
        slug="football",
        name="Football",
        emoji="⚽",
        audience="Passionate football fans who follow clubs, transfers, tactics and big matches",
        tagline="Transfers, tactics, rivalries and legends.",
        subcategories=(
            _sub("Transfer sagas and rumours", "transfer", "signing", "deal", "fee"),
            _sub("Tactics and managers", "tactics", "manager", "formation", "press"),
            _sub("Rivalries and derbies", "derby", "rivalry", "clasico"),
            _sub("Legends and career stories", "legend", "career", "goat", "retire"),
            _sub("Club finances and scandals", "financial", "ban", "scandal", "owners"),
            _sub("Upcoming big matches", "preview", "final", "fixture", "champions league"),
        ),
        hot_templates=(
            "{x} latest transfer news [news:3]",
            "{x} match this week reaction [news:7]",
            "{x} controversy [news:7]",
        ),
        evergreen_templates=(
            "{x} greatest moments ever",
            "{x} the story behind it",
            "{x} tactical breakdown explained",
        ),
        hook_style="Start with the result, the fee or the moment fans still argue about.",
        editing_style="High energy: match clips, stat overlays, quick rhythm cuts.",
    ),
    NichePreset(
        slug="cooking",
        name="Cooking & Food",
        emoji="🍳",
        audience="Home cooks and food lovers who want impressive, reliable recipes and food stories",
        tagline="Viral recipes, techniques and food science.",
        subcategories=(
            _sub("Viral recipes", "viral recipe", "tiktok recipe", "trending recipe"),
            _sub("Technique and food science", "technique", "why it works", "science"),
            _sub("Budget and quick meals", "budget", "30 minute", "easy dinner"),
            _sub("Restaurant secrets and copycats", "copycat", "restaurant secret", "chain"),
            _sub("Food history and origins", "origin", "history of", "traditional"),
        ),
        hot_templates=(
            "{x} viral recipe trending now [news:7]",
            "{x} food trend this week [news:7]",
            "{x} new food controversy [news:14]",
        ),
        evergreen_templates=(
            "{x} mistakes everyone makes",
            "{x} the secret technique",
            "{x} how it is really made",
        ),
        hook_style="Show the finished dish first, then the one trick that makes it work.",
        editing_style="Close-up macro shots, ASMR sound, step captions, bright warm grading.",
    ),
    NichePreset(
        slug="trading",
        name="Trading & Markets",
        emoji="📈",
        audience="Retail traders and investors who want market context, strategies and honest lessons",
        tagline="Market moves, strategies, crashes and psychology. Educational, not advice.",
        subcategories=(
            _sub("Market moves and crashes", "crash", "rally", "selloff", "bubble"),
            _sub("Trading strategies explained", "strategy", "setup", "backtest", "risk"),
            _sub("Crypto and emerging assets", "bitcoin", "crypto", "etf", "altcoin"),
            _sub("Trader psychology and mistakes", "psychology", "blew up", "mistake"),
            _sub("Famous traders and collapses", "hedge fund", "fraud", "short squeeze"),
        ),
        hot_templates=(
            "{x} market move today why [news:3]",
            "{x} this week analysis [news:7]",
            "{x} warning signs [news:14]",
        ),
        evergreen_templates=(
            "{x} how it actually works",
            "{x} biggest mistakes beginners make",
            "{x} what went wrong case study",
        ),
        hook_style="Lead with the loss, the gain or the number, then explain the mechanism. Never promise returns.",
        editing_style="Chart animations, data callouts, clean dark theme.",
    ),
    NichePreset(
        slug="cars",
        name="Cars & Motoring",
        emoji="🚗",
        audience="Car enthusiasts who love new releases, performance, car culture and ownership stories",
        tagline="Launches, tech, rivalries and car culture.",
        subcategories=(
            _sub("New car launches and leaks", "reveal", "launch", "leak", "debut"),
            _sub("EVs and automotive tech", "electric", "ev", "battery", "autonomous"),
            _sub("Supercars and performance", "supercar", "0-60", "nurburgring", "horsepower"),
            _sub("Car brands rise and fall", "bankrupt", "recall", "brand history"),
            _sub("Ownership, cost and reliability", "reliability", "cost", "problems"),
        ),
        hot_templates=(
            "{x} new reveal this week [news:7]",
            "{x} recall or controversy [news:14]",
            "{x} spotted testing leaked [news:7]",
        ),
        evergreen_templates=("{x} the real story", "{x} why it failed or won", "{x} explained"),
        hook_style="Open on the most dramatic shot or number: price, speed or failure.",
        editing_style="Rolling shots, engine audio, spec overlays, rapid cuts.",
    ),
    NichePreset(
        slug="technology-ai",
        name="Technology & AI",
        emoji="🤖",
        audience="Tech-curious viewers who want to understand AI, gadgets and what is coming next",
        tagline="AI breakthroughs, gadgets, big-tech battles.",
        subcategories=(
            _sub("AI breakthroughs and tools", "ai", "model", "openai", "agent"),
            _sub("Big tech battles", "apple", "google", "microsoft", "antitrust"),
            _sub("Gadgets and launches", "iphone", "launch", "review"),
            _sub("Startups and failures", "startup", "funding", "collapse"),
            _sub("Cybersecurity and privacy", "breach", "hack", "privacy"),
        ),
        hot_templates=(
            "{x} announced this week [news:7]",
            "{x} just launched [news:3]",
            "{x} backlash [news:7]",
        ),
        evergreen_templates=(
            "{x} how it works explained",
            "{x} what it means for you",
            "{x} the story behind",
        ),
        hook_style="Lead with what just changed and why it affects the viewer personally.",
        editing_style="Clean screen captures, sleek motion graphics, crisp pacing.",
    ),
    NichePreset(
        slug="fitness-health",
        name="Fitness & Health",
        emoji="💪",
        audience="People who want practical, evidence-based training, nutrition and wellness guidance",
        tagline="Training, nutrition and myths busted. General information only.",
        subcategories=(
            _sub("Training methods that work", "workout", "program", "hypertrophy"),
            _sub("Nutrition and diet myths", "diet", "protein", "myth"),
            _sub("Transformations and athletes", "transformation", "athlete", "routine"),
            _sub("Recovery, sleep and longevity", "sleep", "recovery", "longevity"),
        ),
        hot_templates=(
            "{x} new study this week [news:7]",
            "{x} trend going viral [news:7]",
            "{x} debunked [news:14]",
        ),
        evergreen_templates=(
            "{x} what science actually says",
            "{x} mistakes holding you back",
            "{x} the simple method",
        ),
        hook_style="Challenge a belief the viewer holds, then show what evidence says.",
        editing_style="Energetic demo footage, on-screen cues, motivational pacing.",
    ),
    NichePreset(
        slug="true-crime",
        name="True Crime & Mysteries",
        emoji="🕵️",
        audience="Viewers who enjoy documented true crime cases, investigations and unsolved mysteries",
        tagline="Documented cases told with care for victims.",
        subcategories=(
            _sub("Famous cases and investigations", "case", "investigation", "trial"),
            _sub("Unsolved mysteries", "unsolved", "disappearance", "cold case"),
            _sub("Heists and cons", "heist", "scam", "fraud"),
            _sub("Newly reopened cases", "reopened", "dna", "new evidence"),
        ),
        hot_templates=(
            "{x} new evidence [news:14]",
            "{x} case reopened [news:30]",
            "{x} verdict this week [news:7]",
        ),
        evergreen_templates=(
            "{x} the full timeline",
            "{x} what investigators missed",
            "{x} untold details",
        ),
        hook_style="Open on the unanswered question the case turns on. Respect victims; stick to documented facts.",
        editing_style="Moody grading, slow reveals, document and map overlays.",
    ),
    NichePreset(
        slug="gaming",
        name="Gaming",
        emoji="🎮",
        audience="Gamers who follow releases, industry drama, game design and esports",
        tagline="Releases, industry drama, design deep dives.",
        subcategories=(
            _sub("Upcoming releases and leaks", "release date", "trailer", "leak"),
            _sub("Industry drama and studio stories", "layoffs", "studio", "controversy"),
            _sub("Game design deep dives", "design", "mechanics", "why it works"),
            _sub("Esports and competitive", "esports", "tournament", "meta"),
        ),
        hot_templates=(
            "{x} trailer reaction [news:7]",
            "{x} announced [news:3]",
            "{x} drama [news:7]",
        ),
        evergreen_templates=("{x} the untold story", "{x} what went wrong", "{x} hidden details"),
        hook_style="Start with the clip, reveal or controversy the community is debating.",
        editing_style="Gameplay b-roll, meme-aware timing, dynamic zooms.",
    ),
)

_BY_SLUG = {preset.slug: preset for preset in PRESETS}


def slugify(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", value.casefold()).strip("-")[:48] or "niche"


def get_preset(slug: str | None) -> NichePreset | None:
    return _BY_SLUG.get(slug or "")


def build_custom_preset(label: str) -> NichePreset:
    """Create a preset for any free-text niche from generic, proven angles."""
    clean = " ".join(label.split())[:60] or "General"
    return NichePreset(
        slug=f"{CUSTOM_PREFIX}{slugify(clean)}",
        name=clean,
        emoji="✨",
        audience=f"People passionate about {clean} who want exciting, high-value videos about it",
        tagline=f"Custom niche: {clean}.",
        subcategories=(
            _sub(f"{clean}: breaking news and trends", "news", "trend", "latest"),
            _sub(f"{clean}: controversies and drama", "controversy", "drama", "debate"),
            _sub(f"{clean}: untold stories", "untold", "story", "behind the scenes"),
            _sub(f"{clean}: explainers and guides", "explained", "guide", "how to"),
            _sub(f"{clean}: rankings and comparisons", "best", "vs", "ranked"),
        ),
    )


def resolve_preset(slug: str | None, custom_label: str | None) -> NichePreset | None:
    if slug and (preset := get_preset(slug)):
        return preset
    if custom_label and custom_label.strip():
        return build_custom_preset(custom_label)
    return None


def preset_for_active(active_niche: str | None, label: str | None) -> NichePreset:
    """The preset for the stored active niche, falling back to the default."""
    if active_niche and (preset := get_preset(active_niche)):
        return preset
    if active_niche and active_niche.startswith(CUSTOM_PREFIX) and label:
        return build_custom_preset(label)
    return _BY_SLUG[DEFAULT_PRESET_SLUG]
