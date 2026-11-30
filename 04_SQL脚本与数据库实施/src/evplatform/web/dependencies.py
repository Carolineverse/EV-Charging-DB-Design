from collections.abc import Callable

from fastapi import Depends, Header, HTTPException, Request, status

from evplatform.web.access import AccountContext, load_account_context
from evplatform.web.security import TokenError


def get_session(request: Request):
    with request.app.state.session_factory() as session:
        yield session


def current_account(
    request: Request,
    authorization: str | None = Header(default=None),
    session=Depends(get_session),
) -> AccountContext:
    scheme, _, token = (authorization or "").partition(" ")
    if scheme.lower() != "bearer" or not token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="请先登录",
            headers={"WWW-Authenticate": "Bearer"},
        )
    try:
        account_id = request.app.state.token_service.verify(token)
    except TokenError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="登录已失效，请重新登录",
            headers={"WWW-Authenticate": "Bearer"},
        ) from exc
    account = load_account_context(session, account_id)
    if account is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="账号不可用，请重新登录",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return account


def require_permission(permission_code: str, *scopes: str, roles: tuple[str, ...] = ()) -> Callable:
    def dependency(account: AccountContext = Depends(current_account)) -> AccountContext:
        scope = account.scope_for(permission_code)
        if scope is None or (scopes and scope not in scopes) or (roles and account.role_code not in roles):
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="没有执行此操作的权限")
        return account

    return dependency
