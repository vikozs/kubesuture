# KubeSuture

[![License: MIT](https://img.shields.io/badge/License-MIT-green.svg)](https://opensource.org/licenses/MIT)

An experimental translator from OpenShift Routes to plain Kubernetes Ingresses.

KubeSuture is one of three tools built from the same one-sentence Kubernetes portability brief,
each written end to end by a different AI assistant: [kubeport](https://github.com/vikozs/kubeport)
(Claude), [kubeproof](https://github.com/vikozs/kubeproof) (GitHub Copilot) and KubeSuture (Gemini).
Gemini read the brief most expansively and pitched a cross-distribution remediation and drift
engine for k3s, managed Kubernetes and OpenShift. The code is kept as Gemini wrote it, because the
gap between that pitch and what shipped is part of what the experiment shows. The comparison is
written up at [kosir.pro/writing/three-ais-three-tools](https://kosir.pro/writing/three-ais-three-tools/).

## What it does today

| Command | Status |
|---|---|
| `kubesuture translate -f route.yaml` | Works. Converts a single OpenShift `Route` into a `networking.k8s.io/v1` `Ingress` (host, service, port, TLS secret name). Other kinds are reported as not converted. |
| `kubesuture diagnose` | Placeholder. Prints fixed sample output; it does not contact a cluster. |

Not implemented: SCC translation, an edge health daemon, GitOps pull requests, support for
multi-document YAML.

## Install

Requires Python 3 and PyYAML.

```bash
pip install pyyaml
curl -sSL https://raw.githubusercontent.com/vikozs/kubesuture/main/kubesuture.py -o kubesuture
chmod +x kubesuture
./kubesuture translate -f my-route.yaml
```

`install.sh` does the same and puts the script in `/usr/local/bin` (uses `sudo`).

## License

MIT
