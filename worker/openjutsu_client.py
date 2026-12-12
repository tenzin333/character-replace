"""Client for interacting with the OpenJutsu API."""

from urllib.parse import urlsplit

import httpx


class OpenJutsuClient:
    def __init__(self, base_url, password, *, public_origin=None):
        headers = {}
        if public_origin is not None:
            origin = urlsplit(public_origin)
            if origin.scheme != "https" or not origin.hostname or origin.username is not None:
                raise ValueError(
                    "Set OPENJUTSU_PUBLIC_ORIGIN to the HTTPS origin from the Pod bootstrap."
                )
            # The Runpod bootstrap checks the public host even for loopback requests.
            headers["Host"] = origin.netloc
        self.client = httpx.Client(
            base_url=base_url,
            auth=("openjutsu", password),
            headers=headers,
            timeout=httpx.Timeout(120, connect=10),
            trust_env=False,
        )

    def get(self, path, **kwargs):
        return self.client.get(path, **kwargs)

    def post(self, path, **kwargs):
        return self.client.post(path, **kwargs)

    def stream(self, method, path, **kwargs):
        return self.client.stream(method, path, **kwargs)

    def close(self):
        self.client.close()

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_value, traceback):
        self.close()
