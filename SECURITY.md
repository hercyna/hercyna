# Security Policy

## Scope

Hercyna publishes static HTML, CSS and JS result pages. It publishes verification tooling (`bench verify`) and the `hercyna` kit on PyPI. Its adapter benchmarks are meant to run inside isolated virtual environments. The community pack check reads each submitted pack as data.

## Supported Versions

I fix security problems in the latest release only. Today that is v3.2.x. It covers:

- the benchmark at v3.2.x,
- the `hercyna` kit 0.2.2 on PyPI,
- the community pack check for pull requests that touch `submissions/`.

Earlier releases stay available as archives. They receive no security fixes. The frozen files `protocol/v1.json`, `protocol/v2.json` and `protocol/v3.json` are the same in v3.2.x as in v3.0.0.

## Reporting a Vulnerability

Do not open a public GitHub issue for security vulnerabilities, credential exposure or verification bypasses.

1. Report against `hercyna/hercyna` with GitHub Private Vulnerability Reporting. It is on the Security advisories tab of the repository. You can also contact the maintainer through the links in `/.well-known/security.txt`.
2. Include:
   - the affected file path or command (`bench ...` or `hercyna ...`),
   - reproduction steps or a minimal proof of concept,
   - an impact assessment. Examples are a text-free leak, a CSP bypass, a verification bypass, a pack that makes the check run code and a dependency issue.
3. I aim to acknowledge receipt within 5 business days. I aim to share a remediation or coordinated disclosure plan within 15 business days.

## Security Guarantees in This Build

- Static site builds emit zero inline scripts and zero inline styles. They enforce a strict `Content-Security-Policy` without `unsafe-inline`.
- Submitted benchmark packs (`bench verify`) reject private view directories. They are checked for free-form text leaks (`textfree.py`).
- The community pack check runs no submitted code. It uses the workflow, the script and the kit of the base branch. It never checks out the pull request. Its token can read the repository and nothing else. The job has no secret.
- The `hercyna` kit has no dependency.
- Provider API keys remain in OS Keychain storage. They never enter git history, `Dockerfile` or container configuration.
