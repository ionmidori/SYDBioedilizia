"""
The signed-in user and their chats (one chat = one quote, one chat open at a time).

- GET  /api/me/chat                 — the user's chat id, assigned by the backend on first call
- GET  /api/me/chats                — every chat with its title, date and quote
- POST /api/me/chats                — start a new chat; the one left is frozen
- POST /api/me/chats/{chat_id}/open — go back to an earlier chat

See src/services/user_chat.
"""
from fastapi import APIRouter, Depends, Path, Request
from src.auth.jwt_handler import verify_token
from src.core.exceptions import UserChatSignInRequired
from src.core.rate_limit import limiter
from src.db.firebase_client import get_async_firestore_client
from src.schemas.internal import UserSession
from src.schemas.user_chat import NewChatRequest, UserChatList, UserChatResponse
from src.services.user_chat.chats import list_chats, open_chat, start_new_chat
from src.services.user_chat.service import resolve_user_chat

router = APIRouter(prefix="/api/me", tags=["me"])


@router.get("/chat", response_model=UserChatResponse, summary="The signed-in user's chat")
@limiter.limit("60/minute")
async def get_my_chat(
    request: Request,  # pyright: ignore[reportUnusedParameter]  # required by slowapi
    user_session: UserSession = Depends(verify_token),
) -> UserChatResponse:
    chat = await resolve_user_chat(get_async_firestore_client(), _registered_uid(user_session))
    return UserChatResponse(chat_id=chat.chat_id, created=chat.created)


def _registered_uid(user_session: UserSession) -> str:
    # Guests keep the chat id their client chose: at login the guest claim
    # brings their chat into the account's.
    if user_session.is_guest:
        raise UserChatSignInRequired()
    return user_session.uid


@router.get("/chats", response_model=UserChatList, summary="The signed-in user's chats, latest activity first")
@limiter.limit("60/minute")
async def list_my_chats(
    request: Request,  # pyright: ignore[reportUnusedParameter]  # required by slowapi
    user_session: UserSession = Depends(verify_token),
) -> UserChatList:
    uid = _registered_uid(user_session)
    return UserChatList(chats=await list_chats(get_async_firestore_client(), uid))


@router.post("/chats", response_model=UserChatResponse, summary="Start a new chat, freezing the current one")
@limiter.limit("20/minute")
async def start_my_new_chat(
    request: Request,  # pyright: ignore[reportUnusedParameter]  # required by slowapi
    body: NewChatRequest,
    user_session: UserSession = Depends(verify_token),
) -> UserChatResponse:
    """Nothing is deleted: the current chat stays with its quote, for the team and to go
    back to. `created` false: the chat answered was already there (empty, or opened
    meanwhile by a second click or device)."""
    uid = _registered_uid(user_session)
    chat = await start_new_chat(get_async_firestore_client(), uid, body.from_chat_id)
    return UserChatResponse(chat_id=chat.chat_id, created=chat.created)


@router.post("/chats/{chat_id}/open", response_model=UserChatResponse, summary="Go back to an earlier chat")
@limiter.limit("20/minute")
async def open_my_chat(
    request: Request,  # pyright: ignore[reportUnusedParameter]  # required by slowapi
    chat_id: str = Path(..., min_length=1, max_length=128, pattern=r"^[a-zA-Z0-9_-]+$"),
    user_session: UserSession = Depends(verify_token),
) -> UserChatResponse:
    """The chat they leave is frozen. 404 not a chat of theirs, 409 CHAT_NOT_OPENABLE."""
    uid = _registered_uid(user_session)
    chat = await open_chat(get_async_firestore_client(), uid, chat_id)
    return UserChatResponse(chat_id=chat.chat_id, created=chat.created)
