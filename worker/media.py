import os
from contextlib import contextmanager
from urllib.parse import quote

import httpx


@contextmanager
def open_private_media():
    url = os.environ["SUPABASE_URL"].rstrip("/")
    key = os.environ["SUPABASE_SERVICE_ROLE_KEY"]
    with httpx.Client(
        base_url=f"{url}/storage/v1/",
        headers={"apikey": key, "Authorization": f"Bearer {key}"},
        timeout=httpx.Timeout(120, connect=10),
        trust_env=False,
    ) as client:
        yield PrivateMedia(client, os.environ.get("SUPABASE_MEDIA_BUCKET", "character-media"))


class PrivateMedia:
    """Transfer objects to and from the private Supabase bucket."""

    def __init__(self, client, bucket):
        self.client = client
        self.bucket = quote(bucket, safe="")

    def download(self, key, destination, limit):
        destination.parent.mkdir(parents=True, exist_ok=True)
        with self.client.stream("GET", f"object/authenticated/{self.bucket}/{quote(key)}") as response:
            response.raise_for_status()
            with destination.open("xb") as stream:
                size = 0
                for chunk in response.iter_bytes():
                    size += len(chunk)
                    if size > limit:
                        raise ValueError("Stored input exceeds the byte limit.")
                    stream.write(chunk)

    def upload_video(self, key, path, *, overwrite=True):
        self.upload(key, path, "video/mp4", overwrite=overwrite)

    def upload(self, key, path, content_type, *, overwrite=True):
        with path.open("rb") as stream:
            response = self.client.post(
                f"object/{self.bucket}/{quote(key)}",
                content=iter(lambda: stream.read(1024 * 1024), b""),
                headers={
                    "Content-Type": content_type,
                    "Content-Length": str(path.stat().st_size),
                    "x-upsert": "true" if overwrite else "false",
                },
            )
        response.raise_for_status()
