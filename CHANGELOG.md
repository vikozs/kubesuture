# Changelog

## [Unreleased]

The first maintained version after the original experiment. The code exactly as Gemini wrote it is at
[519b597](https://github.com/vikozs/kubesuture/tree/519b597).

### Translation

- The pod port of a Route is translated to the port of the Service, when the Service is in the input. `-f` can be
  repeated for that, and `--service-port` gives the port by hand. Named ports are kept as names, and a Route without
  a port is no longer sent to port 80.
- `spec.path` is kept.
- Passthrough and reencrypt termination, address limits (`ip_whitelist`, `ip_allowlist`) and a Route without a host
  are refused with a reason, because their Ingress would not work or would be open to more clients. `--host` gives
  the missing host.
- A certificate in the Route becomes a `kubernetes.io/tls` Secret, and `externalCertificate` is used by name.
  Otherwise a message says which Secret to create.
- Labels and unrelated annotations are kept. Dropped OpenShift annotations, `alternateBackends`, wildcard hosts and
  the policy for plain HTTP are reported on stderr.
- The namespace is written only when the Route has one.
- Files with several documents and the List printed by `oc get routes -o yaml` are read.

### Command line

- Exit codes: 0 everything was converted, 1 something was not, 2 bad usage or unreadable input.
- Empty, malformed and unexpected input gives a one-line error instead of a stack trace.
- `diagnose` says that it is not implemented. It used to print fixed sample output.

### Installation

- `install.sh` checks for PyYAML first, stops on a failed download, uses a private temporary file, and installs the
  command as root's.
