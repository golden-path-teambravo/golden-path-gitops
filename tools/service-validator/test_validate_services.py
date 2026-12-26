#!/usr/bin/env python3
"""Tests for validate_services.py.

Usage: test_validate_services.py [GITOPS_ROOT]   (default: this repository)

Each case copies the chart, ApplicationSets and namespaces of GITOPS_ROOT into
a temporary folder, writes its own services/ tree and runs the validator with
the real Helm. A case passes when the validator exits as expected and reports
exactly the expected finding codes.
"""
import os
import re
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(sys.argv[1] if len(sys.argv) > 1 else os.path.join(HERE, "..", ".."))
VALIDATOR = os.path.join(HERE, "validate_services.py")
DIGEST = "sha256:" + "a" * 64
OTHER = "sha256:" + "b" * 64
results = []

# Pre-TEAMBRAVO-81 dev ApplicationSet generator (services/*/*/), to show what
# the validator reports for a permissive generator.
PERMISSIVE = """apiVersion: argoproj.io/v1alpha1
kind: ApplicationSet
metadata: {name: dev-services, namespace: argocd}
spec:
  generators:
    - git: {repoURL: x, revision: main, files: [{path: "services/*/*/values-dev.yaml"}]}
  template:
    metadata: {name: "{{ index .path.segments 1 }}-{{ .path.basename }}-dev"}
"""


def values(digest=DIGEST, extra=""):
    return f"image:\n  repository: nginx\n  digest: \"{digest}\"\n{extra}"


def tree(files, sets=None):
    d = tempfile.mkdtemp()
    for sub in ("charts", "platform"):
        shutil.copytree(os.path.join(ROOT, sub), os.path.join(d, sub))
    os.makedirs(os.path.join(d, "argocd", "applicationsets"))
    os.makedirs(os.path.join(d, "services"))
    if sets is None:
        for n in os.listdir(os.path.join(ROOT, "argocd", "applicationsets")):
            shutil.copy(os.path.join(ROOT, "argocd", "applicationsets", n), os.path.join(d, "argocd", "applicationsets", n))
    else:
        for n, text in sets.items():
            open(os.path.join(d, "argocd", "applicationsets", n), "w", newline="\n").write(text)
    for path, text in files.items():
        full = os.path.join(d, path)
        os.makedirs(os.path.dirname(full), exist_ok=True)
        open(full, "w", newline="\n").write(text)
    return d


def run(d, *extra):
    p = subprocess.run([sys.executable, VALIDATOR, *extra, d], capture_output=True, text=True)
    return p.returncode, p.stdout + p.stderr


def case(name, files, codes, sets=None, setup=None, contains=None):
    d = tree(files, sets)
    try:
        if setup and setup(d) is False:
            print(f"SKIP  {name} (not supported on this machine)")
            return
        rc, out = run(d)
        got = sorted(set(re.findall(r"^ERROR \[([a-z-]+)\]", out, re.M)))
        ok = got == sorted(set(codes)) and (rc == 0) == (not codes) and rc in (0, 1)
        if contains:
            ok = ok and all(c in out for c in contains)
        results.append(ok)
        print(f"{'PASS' if ok else 'FAIL'}  {name}" + ("" if ok else f"\n      expected {sorted(set(codes))}, got {got} (rc {rc})\n" + "\n".join("      | " + l for l in out.splitlines()[-8:])))
    finally:
        shutil.rmtree(d, ignore_errors=True)


S = "services/"
dev = lambda squad, svc, **kw: {f"{S}{squad}/{svc}/values-dev.yaml": values(**kw)}
prod = lambda squad, svc, **kw: {f"{S}{squad}/{svc}/values-prod.yaml": values(**kw)}


def both(squad, svc, **kw):
    return {**dev(squad, svc, **kw), **prod(squad, svc, **kw)}


print("== the repository itself")
rc, out = run(ROOT)
results.append(rc == 0)
print(f"{'PASS' if rc == 0 else 'FAIL'}  {ROOT} has no findings" + ("" if rc == 0 else "\n" + out))

print("== accepted layouts")
case("a dev and prod service", both("links", "shortener"), [])
case("a dev-only service", dev("growth", "beta"), [])
case("hyphenated service name", both("integrations", "payment-webhook"), [])
case("same service name in two squads (different namespaces)", {**both("links", "api"), **both("growth", "api")}, [])
case("several services in one squad", {**both("links", "web"), **both("links", "worker"), **dev("links", "admin")}, [])
case("different digests in dev and prod (promotion is TEAMBRAVO-57)", {**dev("links", "web"), **prod("links", "web", digest=OTHER)}, [])
case("all six squads", {k: v for s in ("links", "analytics", "accounts", "growth", "integrations", "mobile") for k, v in both(s, "svc").items()}, [])

print("== layout")
case("unknown squad", dev("payments", "web"), ["unknown-squad"])
case("squad name with a hyphen (links-a)", dev("links-a", "web"), ["unknown-squad"])
case("nested service folder, no collision", dev("links", "team/web"), ["layout"])
case("nested folder colliding with an existing service", {**dev("links", "web"), **dev("links", "extra/web")},
     ["layout", "duplicate-app"], contains=["with default file matching"])
case("values file directly in a squad folder", {f"{S}links/values-dev.yaml": values()}, ["layout"])
case("values file directly in services/", {f"{S}values-dev.yaml": values()}, ["layout"])
case("values-staging.yaml", {**dev("links", "web"), f"{S}links/web/values-staging.yaml": values()}, ["layout"])
case("values.yaml without an environment", {f"{S}links/web/values.yaml": values()}, ["layout"])
case("README in a service folder", {**dev("links", "web"), f"{S}links/web/README.md": "x\n"}, ["layout"])
case("upper-case file name", {f"{S}links/web/Values-dev.yaml": values()}, ["layout"])


def symlink(d):
    target = os.path.join(d, "services", "links", "web", "values-dev.yaml")
    try:
        os.symlink(target, os.path.join(d, "services", "links", "web", "values-prod.yaml"))
    except (OSError, NotImplementedError):
        return False


case("symlinked values file", dev("links", "web"), ["symlink"], setup=symlink)

print("== names")
case("upper-case service name", dev("links", "Web"), ["name"])
case("underscore in service name", dev("links", "my_web"), ["name"])
case("dot in service name", dev("links", "my.web"), ["name"])
case("leading hyphen", dev("links", "-web"), ["name"])
case("trailing hyphen", dev("links", "web-"), ["name"])
case("service name longer than a Helm release allows (Helm refuses it too)", dev("links", "a" * 54), ["name", "render"])
case("Application name longer than 63 characters", dev("integrations", "a" * 50), ["name"])

print("== values")
case("prod values without dev values", prod("links", "web"), ["prod-without-dev"])
case("nameOverride", dev("links", "web", extra="nameOverride: other\n"), ["unsafe-override"])
case("fullnameOverride", dev("links", "web", extra="fullnameOverride: hello-web-service\n"), ["unsafe-override"])
case("serviceAccount.name", dev("links", "web", extra="serviceAccount:\n  name: hello-web-service\n"), ["unsafe-override"])
case("serviceAccount.create false (pods would use another account)", dev("links", "web", extra="serviceAccount:\n  create: false\n"), ["unsafe-override"])
case("empty nameOverride is allowed", dev("links", "web", extra="nameOverride: \"\"\nfullnameOverride: \"\"\n"), [])
case("values file is a YAML list", {f"{S}links/web/values-dev.yaml": "- a: 1\n- b: 2\n"}, ["values"])
case("values file has two documents", {f"{S}links/web/values-dev.yaml": values() + "---\nreplicaCount: 3\n"}, ["values"])
case("values file is not valid YAML", {f"{S}links/web/values-dev.yaml": "image: [unclosed\n"}, ["values"])
case("empty values file", {f"{S}links/web/values-dev.yaml": ""}, ["values"])
case("image tag instead of a digest (the chart renders it; only this check refuses it)", dev("links", "web", digest="1.27"), ["values"])
case("missing digest (the chart refuses to render)", {f"{S}links/web/values-dev.yaml": "replicaCount: 1\n"}, ["values", "render"])

print("== rendered resources (real helm template)")
case("web and web-service render the same names", {**dev("links", "web"), **dev("links", "web-service")}, ["duplicate-resource"],
     contains=["Deployment/web-service in links-dev"])
case("the collision is reported in the namespace where it happens",{**dev("growth", "web-service"), **prod("growth", "web"), **dev("growth", "web", digest=OTHER)}, ["duplicate-resource"],
     contains=["in growth-dev"])
case("a name used only in different environments does not collide", {**dev("links", "web-service"), **prod("links", "web-service"), **dev("mobile", "web"), **prod("mobile", "web")}, [])
case("the same pair in different squads does not collide", {**dev("links", "web"), **dev("growth", "web-service")}, [])


def ing(host, more=""):
    return f"ingress:\n  enabled: true\n  hosts:\n    - host: {host}\n      paths: [{{path: /, pathType: Prefix}}]\n{more}"


print("== exposure (same rules as the golden-path admission policies)")
case("ingress with an owned dev host", dev("links", "web", extra=ing("web.links.dev.project-hub.click")), [])
case("ingress with an owned prod host", {**dev("links", "web"), **prod("links", "web", extra=ing("web.links.project-hub.click"))}, [])
case("ingress with an owned host and TLS", dev("links", "web", extra=ing("web.links.dev.project-hub.click",
     "  tls: [{hosts: [web.links.dev.project-hub.click], secretName: web-tls}]\n")), [])
case("ingress with the chart's default host", dev("links", "web", extra="ingress:\n  enabled: true\n"), ["exposure"],
     contains=["'chart-example.local' is not owned by links in dev"])
case("another squad's host", dev("links", "web", extra=ing("web.accounts.dev.project-hub.click")), ["exposure"])
case("prod host in dev values", dev("links", "web", extra=ing("web.links.project-hub.click")), ["exposure"])
case("dev host in prod values", {**dev("links", "web"), **prod("links", "web", extra=ing("web.links.dev.project-hub.click"))}, ["exposure"])
case("squad-level host", dev("links", "web", extra=ing("links.dev.project-hub.click")), ["exposure"])
case("two labels before the squad", dev("links", "web", extra=ing("a.b.links.dev.project-hub.click")), ["exposure"])
case("wildcard host", dev("links", "web", extra=ing("'*.links.dev.project-hub.click'")), ["exposure"])
case("foreign TLS host", dev("links", "web", extra=ing("web.links.dev.project-hub.click",
     "  tls: [{hosts: [web.accounts.dev.project-hub.click], secretName: x}]\n")), ["exposure"])
case("another ingress class", dev("links", "web", extra=ing("web.links.dev.project-hub.click", "  className: alb\n")), ["exposure"])
case("legacy class annotation", dev("links", "web", extra=ing("web.links.dev.project-hub.click",
     "  annotations: {kubernetes.io/ingress.class: traefik}\n")), ["exposure"])
case("external-dns annotation", dev("links", "web", extra=ing("web.links.dev.project-hub.click",
     "  annotations: {external-dns.alpha.kubernetes.io/hostname: web.accounts.dev.project-hub.click}\n")), ["exposure"])
case("Service type LoadBalancer", dev("links", "web", extra="service:\n  type: LoadBalancer\n"), ["exposure"],
     contains=["is type LoadBalancer"])
case("Service type NodePort", dev("links", "web", extra="service:\n  type: NodePort\n"), ["exposure"])
case("Service type ClusterIP (explicit) is allowed", dev("links", "web", extra="service:\n  type: ClusterIP\n"), [])

print("== pod security (restricted standard, TEAMBRAVO-103)")
case("the chart's defaults pass", dev("links", "web"), [])
case("a different non-root user is allowed", dev("links", "web", extra="podSecurityContext:\n  runAsUser: 101\n"), [])
case("root user", dev("links", "web", extra="podSecurityContext:\n  runAsUser: 0\n"), ["security"],
     contains=["must not run as user 0"])
case("runAsNonRoot switched off", dev("links", "web", extra="podSecurityContext:\n  runAsNonRoot: false\n"), ["security"],
     contains=["must run as non-root"])
case("all pod security settings removed", dev("links", "web", extra="podSecurityContext: null\nsecurityContext: null\n"), ["security"])
case("privilege escalation allowed", dev("links", "web", extra="securityContext:\n  allowPrivilegeEscalation: true\n"), ["security"],
     contains=["allowPrivilegeEscalation: false"])
case("privileged container", dev("links", "web", extra="securityContext:\n  privileged: true\n"), ["security"])
case("capability added", dev("links", "web", extra="securityContext:\n  capabilities:\n    add: [NET_ADMIN]\n"), ["security"],
     contains=["NET_ADMIN"])
case("capabilities not dropped", dev("links", "web", extra="securityContext:\n  capabilities:\n    drop: []\n"), ["security"],
     contains=["drop ALL"])
case("seccomp unconfined", dev("links", "web", extra="podSecurityContext:\n  seccompProfile:\n    type: Unconfined\n"), ["security"],
     contains=["seccompProfile RuntimeDefault"])
case("hostPath volume", dev("links", "web", extra="volumes:\n  - name: host\n    hostPath: {path: /}\n"), ["security"],
     contains=["hostPath"])
case("allowed volume types pass", dev("links", "web", extra=(
     "volumes:\n  - name: cache\n    emptyDir: {}\n  - name: config\n    configMap: {name: app}\n"
     "  - name: token\n    projected:\n      sources: []\n")), [])
case("nfs volume", dev("links", "web", extra="volumes:\n  - name: share\n    nfs: {server: nfs.example, path: /}\n"),
     ["security"], contains=["uses nfs"])
case("safe sysctl passes", dev("links", "web", extra=(
     "podSecurityContext:\n  sysctls:\n    - name: net.ipv4.ip_local_port_range\n      value: \"1024 65535\"\n")), [])
case("unsafe sysctl", dev("links", "web", extra=(
     "podSecurityContext:\n  sysctls:\n    - name: kernel.msgmax\n      value: \"65536\"\n")),
     ["security"], contains=["kernel.msgmax"])
case("procMount Unmasked", dev("links", "web", extra="securityContext:\n  procMount: Unmasked\n"),
     ["security"], contains=["procMount"])
case("SELinux type outside the allowed list", dev("links", "web", extra=(
     "podSecurityContext:\n  seLinuxOptions:\n    type: spc_t\n")), ["security"], contains=["spc_t"])
case("SELinux user set", dev("links", "web", extra=(
     "securityContext:\n  seLinuxOptions:\n    user: system_u\n")), ["security"], contains=["seLinuxOptions.user"])
case("AppArmor unconfined", dev("links", "web", extra=(
     "securityContext:\n  appArmorProfile:\n    type: Unconfined\n")), ["security"], contains=["AppArmor"])
case("AppArmor unconfined annotation", dev("links", "web", extra=(
     "podAnnotations:\n  container.apparmor.security.beta.kubernetes.io/service: unconfined\n")),
     ["security"], contains=["AppArmor annotation"])
case("Windows hostProcess", dev("links", "web", extra=(
     "podSecurityContext:\n  windowsOptions:\n    hostProcess: true\n")), ["security"], contains=["hostProcess"])

print("== ApplicationSet simulation")
case("pre-81 generator: hyphenated squad collides with a hyphenated service",
     {**dev("links", "a-web"), **dev("links-a", "web")}, ["unknown-squad", "duplicate-app"],
     sets={"dev-services.yaml": PERMISSIVE}, contains=["links-a-web-dev"])
case("pre-81 generator: nested folder collides under default matching only",
     {**dev("links", "web"), **dev("links", "x/web")}, ["layout", "duplicate-app"],
     sets={"dev-services.yaml": PERMISSIVE}, contains=["with default file matching"])
case("unsupported name template is reported",
     dev("links", "web"), ["applicationset"],
     sets={"dev-services.yaml": PERMISSIVE.replace("{{ .path.basename }}", "{{ .path.basenameNormalized }}")})

print("== tool behaviour")
d = tree(dev("links", "web"))
rc, out = run(d, "--helm", os.path.join(d, "no-such-helm"))
results.append(rc == 2)
print(f"{'PASS' if rc == 2 else 'FAIL'}  missing Helm stops with exit 2 instead of passing")
rc, out = run(d, "--no-render")
results.append(rc == 0 and "render checks skipped" in out)
print(f"{'PASS' if results[-1] else 'FAIL'}  --no-render says the render checks were skipped")
shutil.rmtree(d, ignore_errors=True)
rc, out = run(tempfile.gettempdir())
results.append(rc == 2)
print(f"{'PASS' if rc == 2 else 'FAIL'}  a folder that is not a GitOps checkout stops with exit 2")

print(f"\n{sum(results)} passed, {len(results) - sum(results)} failed")
sys.exit(0 if all(results) else 1)
