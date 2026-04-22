"""Minimal async Bitso HTTP client (public + private).

Implements HMAC-SHA256 request signing per Bitso's private API spec:
    signature = HMAC_SHA256(secret, nonce + http_method + request_path + json_payload)
    header:   Authorization: Bitso <api_key>:<nonce>:<signature>
"""

from __future__ import annotations

import hashlib
import hmac
import json
import threading
import time
from typing import Any
from urllib.parse import urlencode

import httpx

from . import config


class BitsoAPIError(RuntimeError):
    """Raised when the Bitso API returns an error payload or non-2xx status."""


class BitsoClient:
    def __init__(
        self,
        api_key: str | None = None,
        api_secret: str | None = None,
        base_url: str | None = None,
        timeout: float = 20.0,
    ) -> None:
        self.api_key = api_key if api_key is not None else config.get_api_key()
        self.api_secret = api_secret if api_secret is not None else config.get_api_secret()
        self.base_url = (base_url or config.get_base_url()).rstrip("/")
        self._timeout = timeout

        # Process-local monotonic nonce state. The nonce is time-based but
        # guaranteed strictly increasing per-client even for multiple calls
        # issued within the same millisecond (or if the clock goes backwards).
        self._nonce_lock = threading.Lock()
        self._last_nonce: int = 0

        # Reuse a single AsyncClient per BitsoClient instance.
        self._http = httpx.AsyncClient(
            base_url=self.base_url, timeout=self._timeout
        )

    async def aclose(self) -> None:
        """Close the underlying HTTP client. Safe to call multiple times."""
        if self._http is not None and not self._http.is_closed:
            await self._http.aclose()

    # ------------------------------------------------------------------
    # Low-level request helpers
    # ------------------------------------------------------------------
    def _nonce(self) -> str:
        """Return a strictly-increasing millisecond-based nonce (as string).

        Combines wall-clock ms with a monotonic per-process counter so that
        rapid/concurrent requests cannot produce duplicate nonces.
        """
        with self._nonce_lock:
            now_ms = int(time.time() * 1000)
            nxt = now_ms if now_ms > self._last_nonce else self._last_nonce + 1
            self._last_nonce = nxt
            return str(nxt)

    def _sign(self, method: str, request_path: str, body: str) -> dict[str, str]:
        if not self.api_key or not self.api_secret:
            raise BitsoAPIError(
                "Bitso API credentials missing. Set BITSO_API_KEY and BITSO_API_SECRET."
            )
        nonce = self._nonce()
        message = f"{nonce}{method.upper()}{request_path}{body}"
        signature = hmac.new(
            self.api_secret.encode("utf-8"),
            message.encode("utf-8"),
            hashlib.sha256,
        ).hexdigest()
        return {"Authorization": f"Bitso {self.api_key}:{nonce}:{signature}"}

    async def _request(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        json_body: dict[str, Any] | None = None,
        private: bool = False,
    ) -> Any:
        params = {k: v for k, v in (params or {}).items() if v is not None}
        query = f"?{urlencode(params)}" if params else ""
        request_path = f"{path}{query}"

        # Deterministic body: the exact same string is used for signing and
        # for the outgoing HTTP body.
        body_str = ""
        headers: dict[str, str] = {"Accept": "application/json"}

        if json_body is not None:
            body_str = json.dumps(
                json_body, separators=(",", ":"), sort_keys=True
            )
            headers["Content-Type"] = "application/json"

        if private:
            headers.update(self._sign(method, request_path, body_str))

        resp = await self._http.request(
            method,
            request_path,
            headers=headers,
            content=body_str if body_str else None,
        )

        try:
            data = resp.json()
        except ValueError as e:
            raise BitsoAPIError(
                f"Non-JSON response (status={resp.status_code}): {resp.text[:200]}"
            ) from e

        if not resp.is_success or (isinstance(data, dict) and data.get("success") is False):
            err = data.get("error") if isinstance(data, dict) else None
            raise BitsoAPIError(
                f"Bitso API error (status={resp.status_code}): {err or data}"
            )

        if isinstance(data, dict) and "payload" in data:
            return data["payload"]
        return data

    # ------------------------------------------------------------------
    # Public endpoints
    # ------------------------------------------------------------------
    async def list_books(self) -> Any:
        return await self._request("GET", "/v3/available_books/")

    async def ticker(self, book: str) -> Any:
        return await self._request("GET", "/v3/ticker/", params={"book": book})

    async def order_book(self, book: str, aggregate: bool = True) -> Any:
        return await self._request(
            "GET",
            "/v3/order_book/",
            params={"book": book, "aggregate": str(aggregate).lower()},
        )

    async def trades(self, book: str, limit: int = 25) -> Any:
        return await self._request(
            "GET", "/v3/trades/", params={"book": book, "limit": limit}
        )

    # ------------------------------------------------------------------
    # Private endpoints
    # ------------------------------------------------------------------
    async def balances(self) -> Any:
        return await self._request("GET", "/v3/balance/", private=True)

    async def fees(self) -> Any:
        return await self._request("GET", "/v3/fees/", private=True)

    async def place_order(
        self,
        book: str,
        side: str,
        order_type: str,
        major: str | None = None,
        minor: str | None = None,
        price: str | None = None,
        client_id: str | None = None,
        time_in_force: str | None = None,
    ) -> Any:
        payload: dict[str, Any] = {
            "book": book,
            "side": side,
            "type": order_type,
        }
        if major is not None:
            payload["major"] = str(major)
        if minor is not None:
            payload["minor"] = str(minor)
        if price is not None:
            payload["price"] = str(price)
        if client_id is not None:
            payload["client_id"] = client_id
        if time_in_force is not None:
            payload["time_in_force"] = time_in_force
        return await self._request(
            "POST", "/v3/orders/", json_body=payload, private=True
        )

    async def cancel_order(self, oid: str) -> Any:
        return await self._request(
            "DELETE", f"/v3/orders/{oid}/", private=True
        )

    async def open_orders(self, book: str | None = None) -> Any:
        return await self._request(
            "GET", "/v3/open_orders/", params={"book": book}, private=True
        )
