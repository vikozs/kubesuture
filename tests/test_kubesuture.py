import contextlib
import io
import os
import subprocess
import sys
import tempfile
import unittest

import yaml

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import kubesuture  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def route(spec=None, **metadata):
    base = {"host": "app.example.com", "to": {"kind": "Service", "name": "web"}, "port": {"targetPort": 8080}}
    base.update(spec or {})
    return {"apiVersion": "route.openshift.io/v1", "kind": "Route",
            "metadata": {"name": "app", **metadata}, "spec": base}


def service(ports, **metadata):
    return {"apiVersion": "v1", "kind": "Service", "metadata": {"name": "web", **metadata}, "spec": {"ports": ports}}


class Case(unittest.TestCase):
    def run_cli(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = kubesuture.main(list(args))
        return code, out.getvalue(), err.getvalue()

    def translate(self, content, *args):
        if not isinstance(content, str):
            content = yaml.safe_dump_all(content if isinstance(content, list) else [content])
        with tempfile.TemporaryDirectory() as directory:
            path = os.path.join(directory, "in.yaml")
            with open(path, "w", encoding="utf-8") as f:
                f.write(content)
            code, out, err = self.run_cli("translate", "-f", path, *args)
        return code, list(yaml.safe_load_all(out)) if out else [], err

    def ingress(self, content, *args):
        code, objects, err = self.translate(content, *args)
        self.assertEqual(code, 0, err)
        return objects[-1], err

    def refused(self, content, reason, *args):
        code, objects, err = self.translate(content, *args)
        self.assertEqual((code, objects), (1, []), err)
        self.assertIn(reason, err)

    def port(self, *args):
        ingress, err = self.ingress(*args)
        return ingress["spec"]["rules"][0]["http"]["paths"][0]["backend"]["service"]["port"], err


class Ports(Case):
    def test_pod_port_becomes_service_port(self):
        port, err = self.port([route(), service([{"port": 80, "targetPort": 8080}])])
        self.assertEqual((port, err), ({"number": 80}, ""))

    def test_service_without_target_port_uses_its_port(self):
        self.assertEqual(self.port([route(), service([{"port": 1}, {"port": 8080}])])[0], {"number": 8080})

    def test_without_the_service_there_is_a_warning(self):
        port, err = self.port(route())
        self.assertEqual(port, {"number": 8080})
        self.assertIn("add the Service web", err)

    def test_service_port_option(self):
        self.assertEqual(self.port(route(), "--service-port", "80"), ({"number": 80}, ""))

    def test_named_port_is_the_name_in_the_service(self):
        named = route({"port": {"targetPort": "8080-tcp"}})
        self.assertEqual(self.port(named), ({"name": "8080-tcp"}, ""))
        self.assertEqual(self.port([named, service([{"name": "8080-tcp", "port": 80}])])[0], {"number": 80})
        self.refused([named, service([{"name": "http", "port": 80}])], "no port named")

    def test_name_an_ingress_cannot_hold(self):
        self.refused(route({"port": {"targetPort": "a-name-over-fifteen"}}), "cannot use the port name")

    def test_no_port(self):
        for value in ({}, None, {"targetPort": None}):
            self.refused(route({"port": value}), "names no port")
        self.assertEqual(self.port([route({"port": None}), service([{"port": 81}])]), ({"number": 81}, ""))

    def test_port_that_no_service_port_reaches(self):
        self.refused([route(), service([{"port": 80, "targetPort": 9}])], "leads to the pod port 8080")

    def test_named_pod_port(self):
        port, err = self.port([route(), service([{"port": 80, "targetPort": "http"}])])
        self.assertEqual(port, {"number": 80})
        self.assertIn("only port", err)

    def test_service_of_another_namespace_is_not_used(self):
        _, err = self.port([route(namespace="a"), service([{"port": 80, "targetPort": 8080}], namespace="b")])
        self.assertIn("not in the input", err)


class Exposure(Case):
    def test_path_is_kept(self):
        ingress, _ = self.ingress(route({"path": "/public"}))
        self.assertEqual(ingress["spec"]["rules"][0]["http"]["paths"][0]["path"], "/public")

    def test_address_limits_are_refused(self):
        for key in kubesuture.ALLOWLISTS:
            self.refused(route(annotations={key: "10.0.0.0/8"}), "admits only")

    def test_missing_host(self):
        self.refused(route({"host": None}), "every host")
        ingress, _ = self.ingress(route({"host": ""}), "--host", "x.example.com")
        self.assertEqual(ingress["spec"]["rules"][0]["host"], "x.example.com")

    def test_host_option_fits_one_route(self):
        self.assertEqual(self.translate([route(), route()], "--host", "x.example.com")[0], 2)

    def test_split_traffic(self):
        other = [{"kind": "Service", "name": "v2", "weight": 10}]
        self.assertIn("split traffic", self.ingress(route({"alternateBackends": other}))[1])
        self.refused(route({"to": {"kind": "Service", "name": "web", "weight": 0}, "alternateBackends": other}),
                     "sends no traffic")


class Tls(Case):
    def test_terminations_without_equivalent(self):
        for termination in ("passthrough", "reencrypt"):
            self.refused(route({"tls": {"termination": termination}}), termination)

    def test_edge_with_the_default_certificate(self):
        ingress, err = self.ingress(route({"tls": {"termination": "edge"}}))
        self.assertEqual(ingress["spec"]["tls"], [{"hosts": ["app.example.com"], "secretName": "app-tls-cert"}])
        self.assertIn("create the TLS Secret app-tls-cert", err)
        self.assertIn("no plain HTTP", err)

    def test_plain_http_policy(self):
        for policy, message in (("Redirect", "redirects HTTP"), ("Allow", "also serves plain HTTP")):
            tls = {"termination": "edge", "insecureEdgeTerminationPolicy": policy}
            self.assertIn(message, self.ingress(route({"tls": tls}))[1])

    def test_external_certificate(self):
        ingress, err = self.ingress(route({"tls": {"termination": "edge", "externalCertificate": {"name": "mine"}}}))
        self.assertEqual(ingress["spec"]["tls"][0]["secretName"], "mine")
        self.assertNotIn("create the TLS Secret", err)

    def test_inline_certificate_becomes_a_secret(self):
        tls = {"termination": "edge", "certificate": "CERT\n", "key": "KEY", "caCertificate": "CA"}
        code, objects, err = self.translate(route({"tls": tls}, namespace="prod"))
        self.assertEqual((code, len(objects)), (0, 2))
        self.assertEqual(objects[0]["type"], "kubernetes.io/tls")
        self.assertEqual(objects[0]["metadata"], {"namespace": "prod", "name": "app-tls-cert"})
        self.assertEqual(objects[0]["stringData"], {"tls.crt": "CERT\nCA\n", "tls.key": "KEY\n"})
        self.assertEqual(objects[1]["spec"]["tls"][0]["secretName"], "app-tls-cert")
        self.assertNotIn("KEY", err)

    def test_null_tls_is_no_tls(self):
        self.assertNotIn("tls", self.ingress(route({"tls": None}))[0]["spec"])


class Metadata(Case):
    def test_namespace_only_when_given(self):
        self.assertNotIn("namespace", self.ingress(route())[0]["metadata"])
        self.assertEqual(self.ingress(route(namespace="prod"))[0]["metadata"]["namespace"], "prod")

    def test_labels_and_annotations(self):
        ingress, err = self.ingress(route(labels={"a": "b"}, annotations={
            "haproxy.router.openshift.io/timeout": "5s", "openshift.io/host.generated": "true",
            "example.com/owner": "x"}))
        self.assertEqual(ingress["metadata"]["labels"], {"a": "b"})
        self.assertEqual(ingress["metadata"]["annotations"],
                         {kubesuture.ORIGIN: "route.openshift.io/v1", "example.com/owner": "x"})
        self.assertIn("haproxy.router.openshift.io/timeout", err)
        self.assertNotIn("host.generated", err)


class Input(Case):
    def test_list_and_several_documents(self):
        code, objects, _ = self.translate([{"apiVersion": "v1", "kind": "List", "items": [route(), route()]}, route()])
        self.assertEqual((code, len(objects)), (0, 3))

    def test_other_kinds_are_an_error_exit(self):
        self.refused({"apiVersion": "apps.openshift.io/v1", "kind": "DeploymentConfig", "metadata": {"name": "x"}},
                     "no OpenShift Route")
        self.refused({**route(), "apiVersion": "serving.knative.dev/v1"}, "no OpenShift Route")
        code, objects, err = self.translate([route(), {"kind": "ConfigMap", "metadata": {"name": "x"}}])
        self.assertEqual((code, len(objects)), (1, 1), err)

    def test_input_that_is_not_an_object(self):
        for content in ("", "# nothing\n", "- a\n", "text\n", "a: [\n", "kind: List\nitems: 3\n"):
            code, objects, err = self.translate(content)
            self.assertEqual((code, objects), (2, []), content)
            self.assertIn("error:", err)

    def test_yaml_error_does_not_quote_the_file(self):
        _, _, err = self.translate("key: SECRET\n  b: SECRET: [\n")
        self.assertNotIn("SECRET", err)

    def test_missing_file(self):
        self.assertEqual(self.run_cli("translate", "-f", "/nonexistent.yaml")[0], 2)

    def test_null_and_malformed_fields(self):
        self.refused(route({"to": None}), "does not name a Service")
        self.refused({**route(), "metadata": None}, "metadata.name")
        self.refused({**route(), "spec": None}, "spec.host")
        self.refused(route({"tls": "yes"}), "not a mapping")

    def test_messages_stay_on_one_line(self):
        _, _, err = self.translate(route({"to": None}, name="x\n::error::y\x1b[2J"))
        self.assertEqual(len(err.splitlines()), 1)
        self.assertNotIn("\x1b", err)


class Commands(Case):
    def test_diagnose_says_it_does_nothing(self):
        code, out, err = self.run_cli("diagnose")
        self.assertEqual((code, out), (2, ""))
        self.assertIn("not implemented", err)

    def test_script_with_a_narrow_encoding(self):
        done = subprocess.run([sys.executable, os.path.join(ROOT, "kubesuture.py"), "translate", "-f", "-"],
                              input=yaml.safe_dump(route(labels={"a": "\u010d"})).encode(), capture_output=True,
                              env={**os.environ, "PYTHONIOENCODING": "latin-1"})
        self.assertEqual(done.returncode, 0, done.stderr)


class Install(Case):
    def install(self, payload, curl_code=0, has_yaml=True):
        with tempfile.TemporaryDirectory() as directory:
            log = os.path.join(directory, "log")
            source = os.path.join(directory, "payload")
            with open(source, "w", encoding="utf-8") as f:
                f.write(payload)
            stubs = {
                "curl": f'case "$*" in *-f*) ;; *) exit 9;; esac\nfor last; do :; done\ncp "{source}" "$last"\nexit {curl_code}',
                "sudo": 'exec "$@"',
                "install": f'echo "$@" >> "{log}"',
                "python3": f'exec "{sys.executable}" "$@"' if has_yaml else "exit 1",
            }
            for name, body in stubs.items():
                path = os.path.join(directory, name)
                with open(path, "w", encoding="utf-8") as f:
                    f.write("#!/bin/sh\n" + body + "\n")
                os.chmod(path, 0o755)
            done = subprocess.run(["sh", os.path.join(ROOT, "install.sh")], capture_output=True, text=True,
                                  env={**os.environ, "PATH": directory + os.pathsep + os.environ["PATH"]})
            installed = ""
            if os.path.exists(log):
                with open(log, encoding="utf-8") as f:
                    installed = f.read()
        return done.returncode, installed

    def test_installs_for_root(self):
        with open(os.path.join(ROOT, "kubesuture.py"), encoding="utf-8") as f:
            code, installed = self.install(f.read())
        self.assertEqual(code, 0)
        self.assertIn("-o 0 -g 0 -m 0755", installed)
        self.assertNotIn("/tmp/kubesuture", installed)

    def test_nothing_is_installed_on_failure(self):
        for arguments in (("404: Not Found",), ("", 22), ("", 0, False)):
            code, installed = self.install(*arguments)
            self.assertNotEqual(code, 0)
            self.assertEqual(installed, "")


if __name__ == "__main__":
    unittest.main()
