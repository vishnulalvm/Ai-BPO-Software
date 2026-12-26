from typing import Annotated
from urllib.parse import quote
from uuid import UUID

from fastapi import APIRouter, Depends, Request, Response, status
from fastapi.responses import RedirectResponse

from opsdesk_api.deps import CompanyContextDep, SessionDep, require
from opsdesk_api.modules.identity.context import CompanyContext
from opsdesk_api.modules.identity.permissions import Permission

from .offered import ON_AT_MOST
from .schemas import ServerCreate, ServerList, ServerOut, ServerUpdate, SignInAnswer, SignInOut
from .service import MAX_SERVERS, Servers, ServerService

router = APIRouter(tags=["mcp"])

ManagesServers = Annotated[CompanyContext, Depends(require(Permission.INTEGRATIONS_MANAGE))]


def _servers(request: Request) -> Servers:
    found: Servers = request.app.state.servers
    return found


ServersDep = Annotated[Servers, Depends(_servers)]


@router.get("/mcp-servers")
async def list_mcp_servers(context: CompanyContextDep, session: SessionDep, servers: ServersDep) -> ServerList:
    """The MCP servers the company added, each with its tools. An agent has the ones it is given
    (``servers`` of the agent)."""
    items = await ServerService(session, context, servers).list()
    return ServerList(items=items, limit=MAX_SERVERS, tools_limit=ON_AT_MOST)


@router.post("/mcp-servers", status_code=status.HTTP_201_CREATED)
async def add_mcp_server(
    body: ServerCreate, context: ManagesServers, session: SessionDep, servers: ServersDep
) -> ServerOut:
    """Look at an MCP server and keep it. 422 when it cannot be reached, is no MCP server, or asks for a key
    that was not given. With the status "sign-in" it waits for a person to sign in."""
    return await ServerService(session, context, servers).create(body)


@router.patch("/mcp-servers/{server_id}")
async def change_mcp_server(
    server_id: UUID, body: ServerUpdate, context: ManagesServers, session: SessionDep, servers: ServersDep
) -> ServerOut:
    return await ServerService(session, context, servers).update(server_id, body)


@router.post("/mcp-servers/{server_id}/check")
async def check_mcp_server(
    server_id: UUID, context: ManagesServers, session: SessionDep, servers: ServersDep
) -> ServerOut:
    """Look again at what the server offers. Agents are given a new tool only after this."""
    return await ServerService(session, context, servers).check(server_id)


@router.post("/mcp-servers/{server_id}/sign-in")
async def sign_in_to_mcp_server(
    server_id: UUID, context: ManagesServers, session: SessionDep, servers: ServersDep
) -> SignInOut:
    """Begin signing in, or signing in again. The answer is the server's own page: let the person open it."""
    return await ServerService(session, context, servers).sign_in(server_id)


@router.post("/mcp-servers/sign-in")
async def finish_mcp_sign_in(
    body: SignInAnswer, context: ManagesServers, session: SessionDep, servers: ServersDep
) -> ServerOut:
    """The person who began a sign-in brings back what the sign-in page answered. 409 says why it did not work."""
    return await ServerService(session, context, servers).finish(body.answer.get_secret_value())


@router.delete("/mcp-servers/{server_id}", status_code=status.HTTP_204_NO_CONTENT)
async def remove_mcp_server(
    server_id: UUID, context: ManagesServers, session: SessionDep, servers: ServersDep
) -> Response:
    await ServerService(session, context, servers).delete(server_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/oauth/mcp/{issuer}/callback", include_in_schema=False)
async def mcp_sign_in_callback(issuer: str, request: Request, servers: ServersDep) -> RedirectResponse:
    """Where a server's sign-in page sends a person back. It carries no session, so nothing is decided here:
    the web app, where they are signed in, brings the answer to ``POST /mcp-servers/sign-in``. The answer
    travels after the "#", which browsers send to no server."""
    answer = quote(f"{issuer}/callback?{request.url.query}", safe="")
    return RedirectResponse(f"{servers.settings.web_url}/#/mcp-sign-in?answer={answer}", status_code=303)
