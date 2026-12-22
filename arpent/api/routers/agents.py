"""`/api/v1/agents` (and `/api/v1/assistant/tools`) — the provided agents and each person's own (lot 7).

Provided agents are read-only for everyone; a person's agents are theirs
alone (another person's id answers 404, as for chats). Tool lists and models
are checked against what the server actually offers: an agent cannot be
saved with a tool the site refuses (paid, machine-touching) or one that does
not exist.
"""
from __future__ import annotations

import json
from typing import Annotated, Any, Optional

from fastapi import APIRouter, Depends, HTTPException, Path, Request, Response
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ...appdb.db import get_db
from ...appdb.models import Agent, User, now
from ...assistant import agents
from ..auth import current_user
from ..schemas import AgentIn, AgentOut, AgentPatch, AgentTool, ApiError
from .chats import assistant

router = APIRouter(prefix="/api/v1", tags=["agents"], responses={401: {"model": ApiError}})

DB = Annotated[Session, Depends(get_db)]
CurrentUser = Annotated[User, Depends(current_user)]
AgentId = Annotated[str, Path(max_length=32, pattern=r"^[a-f0-9]{32}$")]
_400: dict[int | str, dict[str, Any]] = {400: {"model": ApiError}}
_403: dict[int | str, dict[str, Any]] = {403: {"model": ApiError}}
_404: dict[int | str, dict[str, Any]] = {404: {"model": ApiError}}
# Dark enough for white initials (WCAG AA, 4.5:1) — axe checks it in E2E.
PALETTE = ("#1f7a6f", "#2f63b3", "#7048b8", "#c0392b", "#b4581c", "#8a6d12", "#0f5c66")


def out(agent: Agent) -> AgentOut:
    seed = agents.provided(agent.slug)  # a personal agent has no slug: no seed
    return AgentOut(id=agent.id, name=agent.name, initials=agent.initials, color=agent.color,
                    description=agent.description, instructions=agent.instructions,
                    tools=agents.tool_names(agent), model=agent.model,
                    system=agent.owner_id is None, consults=agents.is_general(agent),
                    examples=list(seed.examples) if seed else [], created_at=agent.created_at)


async def _checked_tools(tools: Optional[list[str]], withheld: list[str] | None = None) -> Optional[str]:
    if tools is None:
        return None
    offered = {name for name, _ in await agents.available_tools()}
    unknown = sorted(set(tools) - offered)
    if unknown:
        raise HTTPException(status_code=400, detail=f"outil non disponible : {', '.join(unknown)}")
    return json.dumps(sorted({*tools, *(withheld or [])}))


def _checked_model(request: Request, model: Optional[str]) -> Optional[str]:
    if not model:
        return None
    if model not in assistant(request).config.model_ids():
        raise HTTPException(status_code=400, detail="modèle inconnu")
    return model


def _own(db: Session, user: User, agent_id: str) -> Agent:
    agent = agents.get_visible(db, user.id, agent_id)
    if agent is None:
        raise HTTPException(status_code=404, detail="agent introuvable")
    if agent.owner_id is None:
        raise HTTPException(status_code=403, detail="agent fourni avec le site : non modifiable")
    return agent


@router.get("/agents", response_model=list[AgentOut])
def list_agents(db: DB, user: CurrentUser) -> Any:
    """Les agents fournis, puis les vôtres."""
    return [out(a) for a in agents.visible(db, user.id)]


# Not under /agents: « tools » would shadow, or be shadowed by, /agents/{agent_id}.
@router.get("/assistant/tools", response_model=list[AgentTool])
async def agent_tools(user: CurrentUser) -> Any:
    """Les outils qu'un agent peut recevoir (jamais les outils payants)."""
    return [AgentTool(name=n, description=d) for n, d in await agents.available_tools()]


@router.post("/agents", response_model=AgentOut, status_code=201, responses=_400)
async def create_agent(body: AgentIn, request: Request, db: DB, user: CurrentUser) -> Any:
    count = db.scalar(select(func.count()).select_from(Agent).where(Agent.owner_id == user.id))
    if (count or 0) >= agents.MAX_PERSONAL_AGENTS:
        raise HTTPException(status_code=400, detail="trop d'agents : supprimez-en un d'abord")
    agent = Agent(
        owner_id=user.id, name=body.name.strip(), initials=agents.initials_of(body.name),
        color=body.color or PALETTE[(count or 0) % len(PALETTE)],
        description=body.description.strip(), instructions=body.instructions.strip(),
        tools=await _checked_tools(body.tools), model=_checked_model(request, body.model),
    )
    db.add(agent)
    db.commit()
    return out(agent)


@router.get("/agents/{agent_id}", response_model=AgentOut, responses=_404)
def get_agent(agent_id: AgentId, db: DB, user: CurrentUser) -> Any:
    agent = agents.get_visible(db, user.id, agent_id)
    if agent is None:
        raise HTTPException(status_code=404, detail="agent introuvable")
    return out(agent)


@router.patch("/agents/{agent_id}", response_model=AgentOut, responses={**_400, **_403, **_404})
async def update_agent(agent_id: AgentId, body: AgentPatch, request: Request, db: DB,
                       user: CurrentUser) -> Any:
    """Champs absents = inchangés ; `model: ""` revient au modèle par défaut."""
    agent = _own(db, user, agent_id)
    if body.name is not None:
        agent.name, agent.initials = body.name.strip(), agents.initials_of(body.name)
    for field in ("description", "instructions"):
        if (value := getattr(body, field)) is not None:
            setattr(agent, field, value.strip())
    if body.all_tools:
        agent.tools = None
    elif body.tools is not None:
        agent.tools = await _checked_tools(body.tools, agents.withheld_tools(agent))
    if body.model is not None:
        agent.model = _checked_model(request, body.model)
    if body.color:
        agent.color = body.color
    agent.updated_at = now()
    db.commit()
    return out(agent)


@router.delete("/agents/{agent_id}", status_code=204, responses={**_403, **_404})
def delete_agent(agent_id: AgentId, db: DB, user: CurrentUser) -> Response:
    """Ses conversations restent, sans agent."""
    db.delete(_own(db, user, agent_id))
    db.commit()
    return Response(status_code=204)
