from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol
from urllib.parse import urlencode

import httpx

from app.access.errors import unauthorized


@dataclass(frozen=True, slots=True)
class GithubIdentity:
    github_id: int
    login: str
    display_name: str
    avatar_url: str | None


class GithubOAuthClient(Protocol):
    def authorization_url(self, state: str) -> str: ...

    async def exchange(self, code: str) -> GithubIdentity: ...


class HttpGithubOAuthClient:
    def __init__(self, client_id: str, client_secret: str, callback_url: str) -> None:
        self.client_id = client_id
        self.client_secret = client_secret
        self.callback_url = callback_url

    def authorization_url(self, state: str) -> str:
        query = urlencode(
            {
                "client_id": self.client_id,
                "redirect_uri": self.callback_url,
                "scope": "read:user",
                "state": state,
            }
        )
        return f"https://github.com/login/oauth/authorize?{query}"

    async def exchange(self, code: str) -> GithubIdentity:
        async with httpx.AsyncClient(timeout=10) as client:
            token_response = await client.post(
                "https://github.com/login/oauth/access_token",
                headers={"Accept": "application/json"},
                data={
                    "client_id": self.client_id,
                    "client_secret": self.client_secret,
                    "code": code,
                    "redirect_uri": self.callback_url,
                },
            )
            if token_response.is_error:
                raise unauthorized("GitHub rejected the authorization code")
            access_token = token_response.json().get("access_token")
            if not isinstance(access_token, str) or not access_token:
                raise unauthorized("GitHub did not issue an access token")
            user_response = await client.get(
                "https://api.github.com/user",
                headers={
                    "Accept": "application/vnd.github+json",
                    "Authorization": f"Bearer {access_token}",
                    "X-GitHub-Api-Version": "2022-11-28",
                },
            )
            if user_response.is_error:
                raise unauthorized("GitHub user lookup failed")
            payload = user_response.json()
        github_id = payload.get("id")
        login = payload.get("login")
        if not isinstance(github_id, int) or not isinstance(login, str) or not login:
            raise unauthorized("GitHub returned an invalid user identity")
        name = payload.get("name")
        avatar_url = payload.get("avatar_url")
        return GithubIdentity(
            github_id=github_id,
            login=login,
            display_name=name if isinstance(name, str) and name else login,
            avatar_url=avatar_url if isinstance(avatar_url, str) else None,
        )
