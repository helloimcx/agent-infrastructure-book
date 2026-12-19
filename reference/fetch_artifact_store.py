"""Fetch exact official Linux amd64 release assets and verify their published digest."""
import argparse
import hashlib
import json
import re
from pathlib import Path
from urllib.request import Request,urlopen

RELEASES=(("minio","RELEASE.2025-09-07T16-13-09Z"),("mc","RELEASE.2025-08-13T08-35-41Z"))
# Published asset digests verified during Stage 30 CI (run 50234633565).
# Pin the complete byte sequence; avoid public metadata API rate limits.
PINNED={
    "minio":"sha256:7c5bd8512c6e966455b1d198209358b2d191c77a83ab377c4073281065fb855f",
    "mc":"sha256:01f866e9c5f9b87c2b09116fa5d7c06695b106242d829a8bb32990c00312e891",
}
MAX_SIZE=200*1024*1024


def open_url(url):
    if not url.startswith(("https://api.github.com/repos/minio/","https://github.com/minio/")):raise ValueError("official asset origin required")
    return urlopen(Request(url,headers={"User-Agent":"agent-infrastructure-book-artifact-lab"}),timeout=60)


def metadata(repo,tag):
    with open_url(f"https://api.github.com/repos/minio/{repo}/releases/tags/{tag}") as r:
        release=json.loads(r.read(2*1024*1024))
    if release["tag_name"]!=tag:raise ValueError("release mismatch")
    name=f"{repo}.linux-amd64.{tag}"
    assets={a["name"]:a for a in release["assets"]}
    asset=assets[name]
    expected=asset.get("digest") or ""
    if not re.fullmatch(r"sha256:[a-f0-9]{64}",expected):
        # Older assets may have a separate official SHA256 checksum.
        checksum=assets.get(name+".sha256sum") or assets.get(name+".sha256")
        if not checksum:raise ValueError("no official published asset checksum")
        with open_url(checksum["browser_download_url"]) as r:raw=r.read(4096).decode("ascii")
        expected="sha256:"+raw.split()[0]
        if not re.fullmatch(r"sha256:[a-f0-9]{64}",expected):raise ValueError("invalid asset checksum")
    url=f"https://github.com/minio/{repo}/releases/download/{tag}/{name}"
    if asset["browser_download_url"]!=url or not 0<asset["size"]<=200*1024*1024:raise ValueError("invalid asset identity")
    if expected!=PINNED[repo]:raise ValueError("published digest differs from repository pin")
    return url,expected,asset["size"]


def fetch(root,repo,tag,pinned=False):
    url,expected,exact_size=(f"https://github.com/minio/{repo}/releases/download/{tag}/{repo}.linux-amd64.{tag}",
                             PINNED[repo],None) if pinned else metadata(repo,tag)
    tmp=root/(repo+".tmp");sha=hashlib.sha256();size=0
    try:
        with open_url(url) as response,tmp.open("xb") as out:
            while chunk:=response.read(1024*1024):
                size+=len(chunk)
                if size>(exact_size or MAX_SIZE):raise ValueError("asset size exceeded")
                sha.update(chunk);out.write(chunk)
        if not size or (exact_size is not None and size!=exact_size) or "sha256:"+sha.hexdigest()!=expected:raise ValueError("asset integrity mismatch")
        tmp.chmod(0o755);tmp.rename(root/repo)
        print(repo,tag,expected,flush=True)
    finally:tmp.unlink(missing_ok=True)


if __name__=="__main__":
    p=argparse.ArgumentParser();p.add_argument("--output",required=True);p.add_argument("--pinned",action="store_true");a=p.parse_args();root=Path(a.output);root.mkdir(parents=True,exist_ok=False)
    for repo,tag in RELEASES:fetch(root,repo,tag,a.pinned)
