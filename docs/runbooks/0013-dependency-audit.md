# Runtime dependency audit

Run an unfiltered scan from the repository root to see all known findings.

```sh
uv export --locked --no-dev --no-emit-project --quiet -o /tmp/aerosentinel-requirements.txt
uvx --from pip-audit==2.10.0 pip-audit --no-deps --disable-pip \
  -r /tmp/aerosentinel-requirements.txt
```

The dependency update clears 49 of the 50 findings from the December 2026 scan. One remains in Pillow 13.0.0, which is installed transitively. The repository has no application call sites for Pillow's affected `ImageMath` operations. The advisory describes a process crash when those operations divide by zero. [Pillow upstream advisory](https://github.com/python-pillow/Pillow/security/advisories/GHSA-rr9w-vmjp-9cg9)

CI warns about and temporarily allows CVE-2026-137940 for this locked version through January 29, 2027 UTC. The scan fails on any other finding. On January 30 the exception stops applying automatically, even if the lockfile is unchanged.

Once a fixed Pillow build is released, run `uv lock --upgrade-package pillow` and `uv sync --locked`. Run the unfiltered scan and `uv run --locked pytest`. Remove the CI exception after confirming the advisory is gone.
