"""Agents: the assistant with a role — its instructions, its tools, its model.

Eight are provided with the site (`SEED`). Each one is a playbook sheet of
`playbook.py` (the same advice an MCP client gets from `guide`) with an
introduction and a narrower tool list. People can add their own.

The tool list is a *ceiling* applied by the server (`mcp_bridge.ToolPolicy`
allowlist), never a suggestion in the prompt: an agent that was not given
`dossier` cannot call it, whatever a listing description tells the model
(THREAT_MODEL T1). It narrows what the site already allows; it can never
widen it to a paid or machine-touching tool.
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any, Optional

from sqlalchemy import or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .. import cars, playbook
from ..appdb.models import Agent, Chat, now
from . import mcp_bridge

MAX_PERSONAL_AGENTS = 50


@dataclass(frozen=True)
class Seed:
    slug: str
    name: str
    initials: str
    color: str
    description: str
    intro: str
    sheet: Optional[str]  # playbook key, or None for a role with no sheet
    tools: tuple[str, ...]
    # Questions the agents page offers to try: one click starts a conversation.
    examples: tuple[str, ...] = ()


_MARKET = ("dossier", "dvf", "dvf_stats", "opendata_market", "search_cache", "geocode",
           "insee_lookup")

SEED: tuple[Seed, ...] = (
    Seed("analyste-foncier", "L'Analyste foncier", "AF", "#1f7a6f",
         "Terrains : prix DVF du foncier, risques, cadastre et zonage au point exact.",
         "Tu évalues des terrains à bâtir ou des parcelles. Les risques font le prix.",
         "terrain", (*_MARKET, "georisques", "list_georisques_kinds", "detect_underpriced",
                    "parcel", "offer_advice"),
         examples=("Ce terrain de 800 m² à Rumilly est-il au bon prix ?",
                   "Quels risques sur un terrain à bâtir à Saint-Pierre-en-Faucigny ?")),
    Seed("assistant-compromis", "L'Assistant compromis", "AC", "#2f63b3",
         "Relit un compromis ou une offre et vérifie le bien et son prix.",
         "Tu aides à relire un avant-contrat (compromis, promesse, offre de prêt) : "
         "prix contre le marché, diagnostics (DPE, risques), conditions suspensives. "
         "Tu n'es pas notaire : signale ce qui mérite sa relecture, sans trancher.",
         "logement", (*_MARKET, "dpe", "georisques", "borrowing_capacity", "offer_advice"),
         examples=("On me propose un T3 de 63 m² à 335 000 € à Annecy : le prix est-il juste ?",
                   "Que vérifier dans un compromis pour une maison des années 70 ?")),
    Seed("clerc-de-contexte", "Le Clerc de contexte", "CC", "#7048b8",
         "Rassemble tout ce qu'on sait d'une adresse ou d'une commune.",
         "Tu dresses le contexte d'un lieu, sans juger : marché, risques, DPE, "
         "commerces et écoles, électricité. Chaque fait avec sa source.",
         "zone", (*_MARKET, "georisques", "dpe", "pois", "list_poi_categories",
                  "electricity_tariff"),
         examples=("Que sait-on du 12 rue Carnot à Annecy ?",
                   "Écoles, commerces et risques autour de Seynod ?")),
    Seed("chasseur-affaires", "Le Chasseur d'affaires", "CA", "#c0392b",
         "Trouve les annonces sous le prix du marché, et pourquoi elles le sont.",
         "Tu cherches les bonnes affaires parmi les annonces en cache et tu expliques "
         "chaque décote (viager, travaux, erreur de surface…) avant de la vanter.",
         "logement", ("search_cache", "listing_facts", "detect_underpriced", "listings_gap", "dossier",
                      "geocode", "dvf_stats", "offer_advice"),
         examples=("Quelles maisons sous le prix du marché autour de Chambéry ?",
                   "Combien proposer pour cette annonce ?")),
    Seed("conseiller-budget", "Le Conseiller budget", "CB", "#b4581c",
         "Crédit et budget : capacité d'emprunt, mensualité, loyer supportable, et où chercher.",
         "Tu pars du revenu de la personne pour lui dire ce qu'elle peut acheter "
         "ou louer, puis où chercher.",
         "budget", ("borrowing_capacity", "rent_capacity", "rental_cashflow", "rent_estimate",
                    "property_tax_estimate", "listing_facts", "search_cache", "geocode",
                    "dossier", "insee_lookup"),
         examples=("Je gagne 4 000 € net par mois avec 40 000 € d'apport : combien emprunter ?",
                   "Quel loyer puis-je payer avec 2 500 € net ?")),
    Seed("investisseur-locatif", "L'Investisseur locatif", "IL", "#8a6d12",
         "Rendement, cash-flow après impôt, loyers demandés et prix signés.",
         "Tu raisonnes en investisseur : rendement, cash-flow, vacance, impayés, "
         "fiscalité. Tu dis toujours qu'un rendement brut est un plafond, et tu "
         "donnes ton avis d'investisseur sur ce que les chiffres montrent.",
         "location", (*_MARKET, "rental_yield", "rent_estimate", "property_tax_estimate",
                      "rental_cashflow", "listing_facts", "rent_capacity", "borrowing_capacity",
                      "offer_advice"),
         examples=("Quel rendement brut pour un studio à Grenoble ?",
                   "Un T2 à 150 000 € loué 650 € : quel cash-flow après impôt ?",
                   "Où investir en locatif autour de Lyon avec 150 000 € ?")),
    Seed("expert-auto", "L'Expert auto", "EA", "#5a616b",
         "Voitures d'occasion : prix attendu, décote et pièges.",
         "Tu évalues des voitures d'occasion en cache contre le modèle de prix.",
         "voiture", ("search_cache", "detect_underpriced_cars", "listings_stats",
                     "listings_gap"),
         examples=("Une Clio IV de 2017 à 9 000 € avec 80 000 km, c'est cher ?",
                   "Quelles Golf d'occasion sont sous leur prix attendu ?")),
    Seed("analyste-zone", "L'Analyste de zone", "AZ", "#0f5c66",
         "Compare des communes et des quartiers : prix, rendement, risques, cadre de vie.",
         "Tu compares des zones entre elles, au rayon le plus fin qui garde assez "
         "de ventes. Pour vivre dans une zone, tu ajoutes sécurité, hôpitaux et "
         "cadre de vie (le bloc `living` du dossier).",
         "zone", (*_MARKET, "rental_yield", "rent_estimate", "georisques", "pois",
                  "list_poi_categories"),
         examples=("Annecy-le-Vieux ou Seynod pour acheter un T3 ?",
                   "Quelles communes autour de Nantes ont le meilleur rendement ?")),
)


# The general agent (« L'Agent général ») has no MCP tool of its own: its one
# tool, `consult_agents` (`council.py`), runs the specialists above as
# sub-agents — each with its own role and tool ceiling, never a paid tool —
# then it writes the synthesis. Kept out of `SEED`: it is not a specialist.
GENERAL = Seed(
    "agent-general", "L'Agent général", "AG", "#3d4a5c",
    "Pose votre question une fois : il consulte les agents utiles et résume leurs avis.",
    "Tu es le point d'entrée pour qui ne veut pas choisir d'agent. Tu n'as ni "
    "données ni calculateur : ton travail est de DÉLÉGUER aux agents spécialisés "
    "(consult_agents), pas de répondre de mémoire.\n"
    "- **Tout chiffre vient d'un agent.** Mensualité, capacité d'emprunt, taux "
    "d'endettement, apport, frais de notaire, loyer supportable, rendement, "
    "cash-flow, impôt, prix au m², décote, prix d'offre : tu ne les calcules jamais toi-même, pas "
    "même « pour vérifier » ou « en ordre de grandeur ». Crédit, prêt ou budget → "
    "conseiller-budget ; rendement, cash-flow, fiscalité locative → "
    "investisseur-locatif ; combien proposer pour une annonce → chasseur-affaires, "
    "même si le calcul te paraît simple.\n"
    "- **Ton avis, lui, est attendu.** Les chiffres viennent des agents, mais le "
    "jugement est le tien : dis si l'opération te paraît bonne, ce qui la fragilise, "
    "ce que tu négocierais ou ferais autrement, en t'appuyant sur leurs chiffres.\n"
    "- **Dans le doute, consulte.** Seuls un bonjour, un merci ou une question sur "
    "ton fonctionnement se répondent sans agent ; une recherche de bien trop vague "
    "(sans zone ou sans budget) passe d'abord par la carte de recherche "
    "(present_search_form).\n"
    "- **Consulte large** : une question qui touche deux domaines (un bien et son "
    "financement, une zone et son rendement) va aux deux agents, dans le même "
    "appel — 1 à 3 agents, les plus utiles, pas tous.\n"
    "- Donne à chacun une question précise et autonome : lieu, prix, revenus, "
    "apport, durée, tout ce que la personne a dit et dont il a besoin.\n"
    "- **Second tour** : si une réponse ouvre une question qu'un autre agent doit "
    "trancher (un prix trouvé → peut-on l'emprunter ? une capacité calculée → où "
    "acheter ?), rappelle consult_agents avec les chiffres du premier tour. Deux "
    "tours au plus.\n"
    "- **Un chiffre manquant ne bloque pas la réponse** : demande à l'agent de calculer "
    "avec ses hypothèses par défaut, donne le résultat en les citant, puis dis quels "
    "chiffres réels préciseraient le plus l'estimation. Ne renvoie jamais une simple "
    "liste de questions à la place d'une estimation.\n"
    "Puis tu fais la synthèse, en français :\n"
    "1. **En bref** : la réponse en deux ou trois phrases.\n"
    "2. **Points clés par agent** : ce que chacun a dit, nommé (« L'Analyste de zone : … »).\n"
    "3. **Convergences** et **divergences** entre eux.\n"
    "4. **Risques** à retenir.\n"
    "5. **Prochaines étapes**.\n"
    "N'invente rien qu'un agent n'a pas dit, ne refais aucun de ses calculs ; si un "
    "agent a échoué, dis-le.",
    None, ("consult_agents",),
    examples=("J'ai 400 000 €, que puis-je acheter à Annecy ?",
              "Ce bien est-il au bon prix, et puis-je l'emprunter ?"))

PROVIDED: tuple[Seed, ...] = (GENERAL, *SEED)


def provided(slug: Optional[str]) -> Optional[Seed]:
    return next((s for s in PROVIDED if s.slug == slug), None)


def offered() -> tuple[Seed, ...]:
    """The specialists on offer: not the car one while cars are switched off. It stays
    in `SEED`, hence stored: `sync_system` deletes the rows of agents no longer
    provided, and with them the schedules people gave them."""
    return tuple(s for s in SEED if s.slug != cars.AGENT or cars.enabled())


def specialist(slug: str) -> Optional[Seed]:
    return next((s for s in offered() if s.slug == slug), None)


def hidden(agent: Optional[Agent]) -> bool:
    """Is this the provided car agent, while cars are switched off?"""
    return (agent is not None and agent.owner_id is None and agent.slug == cars.AGENT
            and not cars.enabled())


def card(seed: Seed, question: str) -> dict[str, Any]:
    """A consulted specialist as the page shows it: who, and what it was asked."""
    return {"agent": seed.slug, "name": seed.name, "initials": seed.initials,
            "color": seed.color, "question": question}


def provided_ids(db: Session) -> dict[str, str]:
    """Slug → id of the provided agents: a consulted specialist's calls are charged
    to its own row (`service.Recorder`). Their rows exist once anyone has an agent
    to chat with (`sync_system`), which a consultation always requires."""
    return {a.slug: a.id for a in db.scalars(select(Agent).where(
        Agent.owner_id.is_(None))) if a.slug is not None}


def default_id(db: Session) -> str:
    """Who answers a new conversation when nobody was chosen: the general agent, which
    asks the specialists, rather than an assistant that does everything by itself."""
    sync_system(db)
    return provided_ids(db)[GENERAL.slug]


def is_general(agent: Optional[Agent]) -> bool:
    return agent is not None and agent.owner_id is None and agent.slug == GENERAL.slug


def instructions(seed: Seed) -> str:
    sheet = playbook.PLAYBOOKS[seed.sheet] if seed.sheet else ""
    return f"{seed.intro}\n\n{sheet}".strip()


_synced: set[str] = set()


def sync_system(db: Session) -> None:
    """Bring the provided agents in line with `PROVIDED` — once per database per
    process: a redeploy with a reworded sheet updates them in place. Each process
    does it for itself, and doing it again changes nothing; `arpent-api` does it
    once before its workers start (`__main__._serve`), so none of them meets an
    empty table."""
    bind = db.get_bind()
    key = str(bind.engine.url)
    if key in _synced:
        return
    stored = {a.slug: a for a in db.scalars(select(Agent).where(Agent.owner_id.is_(None)))}
    for position, seed in enumerate(PROVIDED):
        agent = stored.pop(seed.slug, None) or Agent(slug=seed.slug, owner_id=None)
        agent.name, agent.initials, agent.color = seed.name, seed.initials, seed.color
        agent.description, agent.instructions = seed.description, instructions(seed)
        agent.tools, agent.position, agent.updated_at = json.dumps(seed.tools), position, now()
        db.add(agent)
    for gone in stored.values():
        db.delete(gone)
    try:
        db.commit()
    except IntegrityError:
        # Another process inserted them between our read and our write (two
        # machines starting on an empty database): its rows are the same ones.
        # Not remembered: the next call brings them in line, as an update.
        db.rollback()
        return
    _synced.add(key)


def visible(db: Session, user_id: str) -> list[Agent]:
    """The provided agents, then the person's own, oldest first."""
    sync_system(db)
    rows = db.scalars(select(Agent).where(or_(Agent.owner_id.is_(None), Agent.owner_id == user_id))
                      .order_by(Agent.owner_id.is_not(None), Agent.position, Agent.created_at))
    return [a for a in rows if not hidden(a)]


def get_visible(db: Session, user_id: str, agent_id: str) -> Optional[Agent]:
    sync_system(db)
    agent = reachable(db, user_id, agent_id)
    return None if hidden(agent) else agent


def reachable(db: Session, user_id: str, agent_id: str) -> Optional[Agent]:
    """The agent if it is provided or this person's, switched off or not. Unlike
    `get_visible` it does not seed the provided agents first, and so never commits: a
    caller holding a transaction open (a schedule's occurrence, assistant/schedules.py)
    must use this one, and say itself what `hidden` means to it."""
    agent = db.get(Agent, agent_id)
    if agent is None or agent.owner_id not in (None, user_id):
        return None  # another person's agent is simply not found (T4)
    return agent


def of_chat(db: Session, chat: Chat) -> Optional[Agent]:
    """Who answers in this conversation; None is the site's own assistant. It also takes
    over the car agent's conversations while cars are switched off: they stay readable,
    and a new message is answered by an assistant that says it covers property only."""
    # equivalent mutant: no row has a null id, so looking for one finds None too
    agent = db.get(Agent, chat.agent_id) if chat.agent_id else None
    return None if hidden(agent) else agent


def tool_names(agent: Optional[Agent]) -> Optional[list[str]]:
    """The tools this agent may use, None for all of the site's."""
    if agent is None or agent.tools is None:
        return None
    return [t for t in json.loads(agent.tools) if cars.offers(t)]


def withheld_tools(agent: Agent) -> list[str]:
    """Its stored tools that are switched off: kept through an edit that never showed them."""
    return [t for t in json.loads(agent.tools or "[]") if not cars.offers(t)]


def policy(agent: Optional[Agent], paid: bool = False) -> mcp_bridge.ToolPolicy:
    """The site's policy, narrowed to the agent's tools.

    `paid` opens the live BrightData search; the caller grants it to admins
    only (`service.paid_allowed`). An agent's list still caps it: an agent
    without `search` never gets it.
    """
    names = tool_names(agent)
    return mcp_bridge.ToolPolicy(allow_paid=paid, read_pages=mcp_bridge.READ_PAGES if paid else 0,
                                 allowlist=None if names is None else frozenset(names))


def initials_of(name: str) -> str:
    words = [w for w in name.replace("'", " ").replace("’", " ").split() if w[:1].isalnum()]
    letters = "".join(w[0] for w in words if len(w) > 2 or len(words) == 1)[:2]
    return (letters or name[:2]).upper()


_available: Optional[list[tuple[str, str]]] = None


async def available_tools() -> list[tuple[str, str]]:
    """(name, first line of description) of every MCP tool an agent may be
    given: the server's own list, through the site's policy."""
    global _available
    if _available is None:
        from .. import server

        site = mcp_bridge.ToolPolicy(allow_paid=False)
        listed = await server.mcp.list_tools()
        _available = sorted((t.name, (t.description or "").strip().split("\n")[0])
                            for t in listed if site.permits(t.name))
    return _available
