#!/usr/bin/env python3
"""
KubeSuture - experimental translator from OpenShift Routes to Kubernetes Ingresses.

What a Route says and an Ingress cannot say is reported on stderr. A Route is
refused when its Ingress would not work, or would be reachable by more clients
than the Route was.
"""

import argparse
import re
import sys

try:
    import yaml
except ImportError:
    sys.exit("kubesuture: PyYAML is missing. Install it with: python3 -m pip install pyyaml")

EXIT_OK = 0
EXIT_NOT_CONVERTED = 1
EXIT_ERROR = 2

ORIGIN = "kubesuture.io/translated-from"
ALLOWLISTS = (
    "haproxy.router.openshift.io/ip_whitelist",
    "haproxy.router.openshift.io/ip_allowlist",
)
# Annotations that describe the Route object itself and mean nothing elsewhere.
BOOKKEEPING = (
    "kubectl.kubernetes.io/last-applied-configuration",
    "openshift.io/host.generated",
)


class InputError(Exception):
    """The input cannot be read as Kubernetes objects."""


class NotConverted(Exception):
    """The Route has no safe Ingress equivalent."""


def printable(value) -> str:
    """Text from a manifest, without characters that could forge terminal or log output."""
    return "".join(c if c.isprintable() else c.encode("unicode_escape").decode("ascii") for c in str(value))


def mapping(parent: dict, key: str, where: str) -> dict:
    """parent[key] as a mapping; a missing or null value is an empty one."""
    value = parent.get(key)
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise NotConverted(f"{where}{key} is not a mapping")
    return value


def text(parent: dict, key: str) -> str:
    value = parent.get(key)
    return value.strip() if isinstance(value, str) else ""


def is_number(value) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def is_route(obj: dict) -> bool:
    # Other projects have a kind named Route too, so the API group decides.
    version = str(obj.get("apiVersion") or "")
    return obj.get("kind") == "Route" and (version == "v1" or version.startswith("route.openshift.io/"))


def valid_port_name(name: str) -> bool:
    """The rule the API server applies to service.port.name in an Ingress."""
    return (
        len(name) <= 15
        and re.fullmatch(r"[a-z0-9]([a-z0-9-]*[a-z0-9])?", name) is not None
        and "--" not in name
        and re.search(r"[a-z]", name) is not None
    )


def find_service(services: list, name: str, namespace: str):
    named = [s for s in services if (s.get("metadata") or {}).get("name") == name]
    for service in named:
        if ((service.get("metadata") or {}).get("namespace") or "") == namespace:
            return service
    if namespace:
        # A Service without a namespace goes where its neighbours go.
        for service in named:
            if not (service.get("metadata") or {}).get("namespace"):
                return service
        return None
    return named[0] if len(named) == 1 else None


def backend_port(target, service, service_name: str, warn) -> dict:
    """Translate spec.port.targetPort of a Route to service.port of an Ingress.

    In a Route a number is a port of the pods and a name is the name of a port
    of the Service. An Ingress wants the number or the name used by the Service.
    """
    if target is not None and not is_number(target) and not isinstance(target, str):
        raise NotConverted("spec.port.targetPort is neither a number nor a name")

    if service is None:
        hint = f"add the Service {service_name} to the input, or give --service-port"
        if target is None or target == "":
            raise NotConverted(f"the Route names no port; {hint}")
        if isinstance(target, str):
            if not valid_port_name(target):
                raise NotConverted(f"an Ingress cannot use the port name {target!r}; {hint}")
            return {"name": target}
        warn(f"the Service {service_name} is not in the input, so the pod port {target} is used as the port "
             f"of the Service; if they differ, {hint}")
        return {"number": target}

    ports = [p for p in (mapping(service, "spec", "").get("ports") or [])
             if isinstance(p, dict) and is_number(p.get("port"))]
    if not ports:
        raise NotConverted(f"the Service {service_name} has no ports")
    if target is None or target == "":
        if len(ports) > 1:
            warn(f"the Route names no port and the Service {service_name} has {len(ports)}; the first one is used")
        return {"number": ports[0]["port"]}
    if isinstance(target, str):
        for port in ports:
            if port.get("name") == target:
                return {"number": port["port"]}
        raise NotConverted(f"the Service {service_name} has no port named {target!r}")
    for port in ports:
        pod_port = port.get("targetPort")
        if (port["port"] if pod_port is None else pod_port) == target:
            return {"number": port["port"]}
    if len(ports) == 1 and isinstance(ports[0].get("targetPort"), str):
        warn(f"the Service {service_name} names its pod port {ports[0]['targetPort']!r}; "
             f"its only port is taken to be the one that reaches {target}")
        return {"number": ports[0]["port"]}
    raise NotConverted(f"no port of the Service {service_name} leads to the pod port {target}")


def convert_metadata(metadata: dict, name: str, warn) -> dict:
    result = {"name": name}
    if metadata.get("namespace"):
        result["namespace"] = metadata["namespace"]
    labels = mapping(metadata, "labels", "metadata.")
    if labels:
        result["labels"] = dict(labels)

    annotations = {ORIGIN: "route.openshift.io/v1"}
    for key, value in mapping(metadata, "annotations", "metadata.").items():
        key = str(key)
        if key in ALLOWLISTS:
            if value is not None and str(value).strip():
                raise NotConverted(f"the Route admits only the addresses in {key}, and the Ingress would admit "
                                   "everyone; set the limit in your ingress controller and remove the annotation first")
        elif key in BOOKKEEPING:
            continue
        elif key.split("/")[0].endswith("openshift.io"):
            warn(f"the annotation {key} has no Ingress equivalent and is dropped")
        else:
            annotations[key] = value
    result["annotations"] = annotations
    return result


def convert_tls(tls: dict, metadata: dict, host: str, warn):
    """Return the tls section of the Ingress and, when the Route carries a certificate, its Secret."""
    termination = text(tls, "termination").lower() or "edge"
    if termination == "passthrough":
        raise NotConverted("passthrough termination: the pods terminate TLS themselves, which a standard Ingress "
                           "cannot express; it needs the TLS passthrough of your ingress controller")
    if termination == "reencrypt":
        raise NotConverted("reencrypt termination: the pods expect TLS, and an Ingress sends them plain HTTP unless "
                           "your ingress controller is told otherwise")
    if termination != "edge":
        raise NotConverted(f"unknown TLS termination {termination!r}")

    policy = text(tls, "insecureEdgeTerminationPolicy").lower()
    if policy == "redirect":
        warn("the Route redirects HTTP to HTTPS; an Ingress does not promise that, so check your ingress controller")
    elif policy == "allow":
        warn("the Route also serves plain HTTP; some ingress controllers redirect it to HTTPS")
    else:
        warn("the Route serves no plain HTTP; an Ingress may, so turn it off in your ingress controller")

    secret_name = f"{metadata['name']}-tls-cert"
    secret = None
    external = text(mapping(tls, "externalCertificate", "spec.tls."), "name")
    certificate, key = text(tls, "certificate"), text(tls, "key")
    if external:
        secret_name = external
    elif certificate and key:
        chain = [certificate]
        if text(tls, "caCertificate"):
            chain.append(text(tls, "caCertificate"))
        secret = {
            "apiVersion": "v1",
            "kind": "Secret",
            "metadata": {k: v for k, v in metadata.items() if k in ("namespace", "labels")},
            "type": "kubernetes.io/tls",
            "stringData": {"tls.crt": "\n".join(chain) + "\n", "tls.key": key + "\n"},
        }
        secret["metadata"]["name"] = secret_name
        warn(f"the output contains the private key of the Route, in the Secret {secret_name}")
    else:
        what = "a certificate without its key" if certificate else "the default certificate of the router"
        warn(f"the Route uses {what}; create the TLS Secret {secret_name} before you apply the Ingress")
    return [{"hosts": [host], "secretName": secret_name}], secret


def convert_openshift_route_to_ingress(route: dict, services=(), host="", service_port=None, warn=None) -> list:
    """Convert a Route. Returns the Ingress, preceded by a Secret when the Route carries its certificate."""
    warn = warn or (lambda message: None)
    metadata = mapping(route, "metadata", "")
    spec = mapping(route, "spec", "")

    name = text(metadata, "name")
    if not name:
        raise NotConverted("metadata.name is missing")
    host = host or text(spec, "host")
    if not host:
        raise NotConverted("spec.host is missing, and an Ingress without a host answers for every host; give --host")

    target = mapping(spec, "to", "spec.")
    service_name = text(target, "name")
    if not service_name or (target.get("kind") or "Service") != "Service":
        raise NotConverted("spec.to does not name a Service")
    alternates = spec.get("alternateBackends") or []
    if alternates:
        if target.get("weight") == 0:
            raise NotConverted(f"the Route sends no traffic to {service_name}, only to alternateBackends")
        warn(f"an Ingress cannot split traffic; alternateBackends are dropped and all of it goes to {service_name}")
    if text(spec, "wildcardPolicy").lower() == "subdomain":
        warn(f"the Route answers for the whole subdomain of {host}; the Ingress only for {host}")

    ingress_metadata = convert_metadata(metadata, name, warn)
    if service_port is not None:
        port = {"number": service_port}
    else:
        service = find_service(list(services), service_name, metadata.get("namespace") or "")
        port = backend_port(mapping(spec, "port", "spec.").get("targetPort"), service, service_name, warn)

    ingress_spec = {}
    secret = None
    if spec.get("tls") is not None:
        ingress_spec["tls"], secret = convert_tls(mapping(spec, "tls", "spec."), ingress_metadata, host, warn)
    ingress_spec["rules"] = [{
        "host": host,
        "http": {"paths": [{
            "path": text(spec, "path") or "/",
            "pathType": "Prefix",
            "backend": {"service": {"name": service_name, "port": port}},
        }]},
    }]
    ingress = {
        "apiVersion": "networking.k8s.io/v1",
        "kind": "Ingress",
        "metadata": ingress_metadata,
        "spec": ingress_spec,
    }
    return [secret, ingress] if secret else [ingress]


def expand(document, where: str) -> list:
    """The objects in a document; the List that `oc get routes -o yaml` prints is opened."""
    if not isinstance(document, dict):
        raise InputError(f"{where} is not a Kubernetes object")
    kind = document.get("kind")
    if isinstance(kind, str) and kind.endswith("List") and "items" in document:
        items = document["items"] or []
        if not isinstance(items, list):
            raise InputError(f"{where}: items is not a list")
        objects = []
        for number, item in enumerate(items, 1):
            if kind != "List" and isinstance(item, dict):
                # Items of a typed list may leave out what the list says.
                item = {"apiVersion": document.get("apiVersion"), "kind": kind[:-4], **item}
            objects += expand(item, f"{where}, item {number}")
        return objects
    return [document]


def load(paths: list) -> list:
    objects = []
    for path in paths:
        try:
            if path == "-":
                content = sys.stdin.read()
            else:
                with open(path, encoding="utf-8-sig") as f:
                    content = f.read()
            documents = list(yaml.safe_load_all(content))
        except OSError as e:
            raise InputError(f"{path}: {e.strerror}") from None
        except UnicodeDecodeError:
            raise InputError(f"{path} is not UTF-8 text") from None
        except yaml.YAMLError as e:
            # The full message quotes the file, which may hold a private key.
            mark = getattr(e, "problem_mark", None)
            raise InputError(f"{path} is not valid YAML" + (f" (line {mark.line + 1})" if mark else "")) from None
        except (ValueError, RecursionError):
            raise InputError(f"{path} is not valid YAML") from None
        for number, document in enumerate(documents, 1):
            if document is not None:
                objects += expand(document, f"{path}, document {number}")
    if not objects:
        raise InputError("the input holds no Kubernetes objects")
    return objects


def say(message: str) -> None:
    print("[KubeSuture] " + printable(message), file=sys.stderr)


def translate(args) -> int:
    try:
        objects = load(args.file)
    except InputError as e:
        say(f"error: {e}")
        return EXIT_ERROR

    routes = [o for o in objects if is_route(o)]
    services = [o for o in objects if o.get("kind") == "Service" and isinstance(o.get("metadata"), dict)]
    if args.host and len(routes) > 1:
        say(f"error: --host fits one Route, and the input has {len(routes)}")
        return EXIT_ERROR

    status = EXIT_OK if routes else EXIT_NOT_CONVERTED
    if not routes:
        say("error: the input has no OpenShift Route")
    output = []
    for obj in objects:
        metadata = obj.get("metadata") if isinstance(obj.get("metadata"), dict) else {}
        label = f"{obj.get('kind')} {metadata.get('name') or '(unnamed)'}"
        if any(obj is s for s in services) and routes:
            continue  # read for its ports, not part of the output
        if not is_route(obj):
            say(f"{label}: not converted, only OpenShift Routes are")
            status = EXIT_NOT_CONVERTED
            continue
        warnings = []
        try:
            output += convert_openshift_route_to_ingress(obj, services, args.host, args.service_port, warnings.append)
        except NotConverted as e:
            say(f"{label}: not converted: {e}")
            status = EXIT_NOT_CONVERTED
            continue
        for warning in warnings:
            say(f"{label}: warning: {warning}")
    if output:
        sys.stdout.write(yaml.safe_dump_all(output, default_flow_style=False, sort_keys=False))
    return status


def port_number(value: str) -> int:
    if not re.fullmatch(r"[0-9]{1,5}", value) or not 1 <= int(value) <= 65535:
        raise argparse.ArgumentTypeError("expected a port from 1 to 65535")
    return int(value)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        prog="kubesuture", description="Translate OpenShift Routes to Kubernetes Ingresses.",
        epilog="Exit codes: 0 everything was converted, 1 something was not, 2 bad usage or unreadable input.")
    subparsers = parser.add_subparsers(dest="command")

    translate_parser = subparsers.add_parser("translate", help="translate the Routes in YAML files")
    translate_parser.add_argument("-f", "--file", required=True, action="append",
                                  help="YAML file, or - for stdin; repeat it to add the Services the Routes point to")
    translate_parser.add_argument("--host", default="", help="host for a Route that has none, or another host")
    translate_parser.add_argument("--service-port", type=port_number, metavar="PORT",
                                  help="port of the Service, when the Service is not in the input")

    subparsers.add_parser("diagnose", help="not implemented")

    args = parser.parse_args(argv)
    if args.command == "translate":
        return translate(args)
    if args.command == "diagnose":
        say("diagnose is not implemented. It does not contact a cluster and has nothing to report.")
        return EXIT_ERROR
    parser.print_help()
    return EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
