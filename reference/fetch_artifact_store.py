"""Fetch exact official Linux amd64 release assets and verify their published digest."""
import argparse
import hashlib
import json
import re
from pathlib import Path
from urllib.request import Request,urlopen

RELEASES=(("minio","RELEASE.2025-09-07T16-13-09Z"),("mc","RELEASE.2025-08-13T08-35-41Z"))


def open_url(url):
    if not url.startswith(("https://api.github.com/repos/minio/","https://github.com/minio/")):raise ValueError("official asset origin required")
    return urlopen(Request(url,headers={"User-Agent":"agent-infrastructure-book-artifact-lab"}),timeout=60)


def fetch(root,repo,tag):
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
    tmp=root/(repo+".tmp");sha=hashlib.sha256();size=0
    try:
        with open_url(url) as response,tmp.open("xb") as out:
            while chunk:=response.read(1024*1024):
                size+=len(chunk)
                if size>asset["size"]:raise ValueError("asset size exceeded")
                sha.update(chunk);out.write(chunk)
        if size!=asset["size"] or "sha256:"+sha.hexdigest()!=expected:raise ValueError("asset integrity mismatch")
        tmp.chmod(0o755);tmp.rename(root/repo)
        print(repo,tag,expected,flush=True)
    finally:tmp.unlink(missing_ok=True)


if __name__=="__main__":
    p=argparse.ArgumentParser();p.add_argument("--output",required=True);a=p.parse_args();root=Path(a.output);root.mkdir(parents=True,exist_ok=False)
    for repo,tag in RELEASES:fetch(root,repo,tag)
