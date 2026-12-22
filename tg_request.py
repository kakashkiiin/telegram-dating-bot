"""Custom HTTPXRequest that reaches api.telegram.org via a known reachable IP.

Some networks/ISPs block particular api.telegram.org IPs returned by DNS.
This request class keeps the correct TLS SNI and Host header while trying
alternative Telegram API IPs.
"""

from typing import Optional, Tuple

import httpx
from telegram.error import NetworkError, TimedOut
from telegram.request import HTTPXRequest
from telegram.request._requestdata import RequestData
from telegram._utils.defaultvalue import DefaultValue
from telegram._utils.types import ODVInput

DEFAULT_NONE: DefaultValue[None] = DefaultValue(None)

API_HOST = "api.telegram.org"
API_IPS = [
    "149.154.167.220",
    "149.154.175.50",
    "149.154.175.215",
    "149.154.166.110",
]


class TelegramIPRequest(HTTPXRequest):
    def __init__(
        self,
        ips: Optional[list[str]] = None,
        connection_pool_size: int = 4,
        read_timeout: float = 30.0,
        write_timeout: float = 20.0,
        connect_timeout: float = 15.0,
        pool_timeout: float = 5.0,
        media_write_timeout: float = 60.0,
    ) -> None:
        super().__init__(
            connection_pool_size=connection_pool_size,
            read_timeout=read_timeout,
            write_timeout=write_timeout,
            connect_timeout=connect_timeout,
            pool_timeout=pool_timeout,
            media_write_timeout=media_write_timeout,
        )
        self._ips = ips or API_IPS
        self._working_ip: Optional[str] = None

    async def do_request(
        self,
        url: str,
        method: str,
        request_data: Optional[RequestData] = None,
        read_timeout: ODVInput[float] = DEFAULT_NONE,
        write_timeout: ODVInput[float] = DEFAULT_NONE,
        connect_timeout: ODVInput[float] = DEFAULT_NONE,
        pool_timeout: ODVInput[float] = DEFAULT_NONE,
    ) -> Tuple[int, bytes]:
        if self._client.is_closed:
            raise RuntimeError("This HTTPXRequest is not initialized!")

        files = request_data.multipart_data if request_data else None
        data = request_data.json_parameters if request_data else None

        if isinstance(read_timeout, DefaultValue):
            read_timeout = self._client.timeout.read
        if isinstance(connect_timeout, DefaultValue):
            connect_timeout = self._client.timeout.connect
        if isinstance(pool_timeout, DefaultValue):
            pool_timeout = self._client.timeout.pool
        if isinstance(write_timeout, DefaultValue):
            write_timeout = (
                self._client.timeout.write if not files else self._media_write_timeout
            )

        timeout = httpx.Timeout(
            connect=connect_timeout,
            read=read_timeout,
            write=write_timeout,
            pool=pool_timeout,
        )

        candidates = (
            [self._working_ip]
            if self._working_ip
            else self._ips
        )

        last_error: Optional[Exception] = None
        for ip in candidates:
            try:
                target_url = url.replace(
                    f"https://{API_HOST}", f"https://{ip}", 1
                )
                req = self._client.build_request(
                    method=method,
                    url=target_url,
                    headers={
                        "User-Agent": self.USER_AGENT,
                        "Host": API_HOST,
                    },
                    timeout=timeout,
                    files=files,
                    data=data,
                    extensions={"sni_hostname": API_HOST},
                )
                res = await self._client.send(req)
                self._working_ip = ip
                return res.status_code, res.content
            except httpx.TimeoutException as err:
                last_error = err
                if isinstance(err, httpx.PoolTimeout):
                    raise TimedOut(message="Pool timeout") from err
                continue
            except httpx.HTTPError as err:
                last_error = err
                self._working_ip = None
                continue

        if isinstance(last_error, httpx.TimeoutException):
            raise TimedOut from last_error
        raise NetworkError(
            f"httpx.{last_error.__class__.__name__}: {last_error}"
        ) from last_error
