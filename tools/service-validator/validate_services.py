#!/usr/bin/env python3
"""Checks the services/ layout of golden-path-gitops before it reaches Argo CD.

Usage: validate_services.py [--no-render] [--helm HELM] GITOPS_ROOT

GITOPS_ROOT is a checkout of golden-path-gitops. Exits 0 when every check
passes, 1 when there are findings and 2 when it cannot run. Needs Python 3.9+
with PyYAML, and Helm for the render checks (--no-render skips them and says
so).

This is a validation tool. Nothing enforces it until it runs as a required
check on pull requests to main. Argo CD itself only enforces the AppProject
rules; see README.md in this folder for which check is which.

What it checks:
  layout     every file under services/ is services/<squad>/<service>/values-<env>.yaml
             with a known squad and env dev or prod; no symlinks or other files
  names      the service name is a DNS label, and the Helm release and generated
             Application names stay within Kubernetes limits
  values     each values file is exactly one YAML mapping with an image digest,
             and does not set nameOverride, fullnameOverride or serviceAccount.name
  prod       a values-prod.yaml needs a values-dev.yaml for the same service
  apps       the Application names the ApplicationSets would generate, simulated
             for both of Argo CD's Git file matching modes, are unique
  render     the shared chart renders each values file as Argo CD would (real
             helm template); rendered objects are only the approved kinds, in the
             destination namespace, with unique identities per namespace, and
             every Deployment uses its own service's ServiceAccount
  exposure   rendered Services are ClusterIP with no external addresses or load
             balancer settings, and Ingresses use class traefik and only hosts the
             squad owns in that environment (the same rules as the admission
             policies in golden-path kubernetes/platform/admission)
"""

import argparse
import fnmatch
import os
import re
import subprocess
import sys

import yaml

SQUADS = ("links", "analytics", "accounts", "growth", "integrations", "mobile")
ENVS = ("dev", "prod")
SERVICE_RE = re.compile(r"^[a-z0-9]([a-z0-9-]*[a-z0-9])?$")
DIGEST_RE = re.compile(r"^sha256:[0-9a-f]{64}$")
HELM_RELEASE_MAX = 53   # Helm refuses longer release names
OBJECT_NAME_MAX = 63    # Application names are kept to a label's length
# The kinds the dev and prod AppProjects allow (kubernetes/argocd/projects in golden-path).
ALLOWED_KINDS = {("", "Service"), ("", "ServiceAccount"), ("apps", "Deployment"), ("networking.k8s.io", "Ingress")}
UNSAFE_KEYS = (("nameOverride",), ("fullnameOverride",), ("serviceAccount", "name"))
# Hosts a squad owns: <service>.<squad>.dev.<domain> in dev, <service>.<squad>.<domain> in prod.
DOMAIN = "project-hub.click"
LABEL_RE = re.compile(r"^[a-z0-9]([-a-z0-9]{0,61}[a-z0-9])?$")
LB_FIELDS = ("externalIPs", "loadBalancerIP", "loadBalancerClass", "loadBalancerSourceRanges")
LB_ANNOTATIONS = ("service.beta.kubernetes.io/", "service.kubernetes.io/")
TOKEN_RE = re.compile(r"\{\{\s*(index \.path\.segments (\d+)|\.path\.(basename|path|filename))\s*\}\}")


class Findings:
    def __init__(self):
        self.items = []

    def add(self, code, where, msg):
        self.items.append((code, where, msg))


def env_of(filename):
    m = re.fullmatch(r"values-([a-z]+)\.yaml", filename)
    return m.group(1) if m and m.group(1) in ENVS else None


def walk_services(root, f):
    """Return {(squad, service): {env: relpath}} for well-formed files; report the rest."""
    services = {}
    base = os.path.join(root, "services")
    if not os.path.isdir(base):
        f.add("layout", "services", "the services/ folder is missing")
        return services
    for dirpath, dirnames, filenames in os.walk(base, followlinks=False):
        for d in list(dirnames):
            if os.path.islink(os.path.join(dirpath, d)):
                f.add("symlink", rel(root, os.path.join(dirpath, d)), "symlinks are not allowed under services/")
                dirnames.remove(d)
        for name in filenames:
            full = os.path.join(dirpath, name)
            path = rel(root, full)
            parts = path.split("/")
            if os.path.islink(full):
                f.add("symlink", path, "symlinks are not allowed under services/")
                continue
            if len(parts) != 4:
                f.add("layout", path, "files must be exactly services/<squad>/<service>/values-<env>.yaml")
                continue
            _, squad, service, filename = parts
            env = env_of(filename)
            if env is None:
                f.add("layout", path, "only values-dev.yaml and values-prod.yaml are allowed in a service folder")
                continue
            if squad not in SQUADS:
                f.add("unknown-squad", path, f"{squad!r} is not one of the squads: {', '.join(SQUADS)}")
                continue
            services.setdefault((squad, service), {})[env] = path
    return services


def rel(root, path):
    return os.path.relpath(path, root).replace(os.sep, "/")


def check_names(services, f):
    for (squad, service), files in sorted(services.items()):
        where = f"services/{squad}/{service}"
        if not SERVICE_RE.match(service):
            f.add("name", where, "the service name must be lowercase letters, digits and inner hyphens")
            continue
        if len(service) > HELM_RELEASE_MAX:
            f.add("name", where, f"the service name is the Helm release name and must be at most {HELM_RELEASE_MAX} characters")
        for env in files:
            app = f"{squad}-{service}-{env}"
            if len(app) > OBJECT_NAME_MAX:
                f.add("name", where, f"the Application name {app} is longer than {OBJECT_NAME_MAX} characters")


def load_values(root, path, f):
    try:
        with open(os.path.join(root, path), encoding="utf-8") as fh:
            docs = list(yaml.safe_load_all(fh))
    except (yaml.YAMLError, UnicodeDecodeError) as e:
        f.add("values", path, f"not valid YAML ({e.__class__.__name__})")
        return None
    # Argo CD's Git file generator turns a list into several Applications with
    # the same name, and an unparsable file stops the whole ApplicationSet.
    if len(docs) != 1 or not isinstance(docs[0], dict) or not docs[0]:
        f.add("values", path, "must be exactly one non-empty YAML mapping (no lists, extra documents or empty files)")
        return None
    return docs[0]


def check_values(root, services, f):
    loaded = {}
    for (squad, service), files in sorted(services.items()):
        if "prod" in files and "dev" not in files:
            f.add("prod-without-dev", files["prod"], "a prod values file needs a values-dev.yaml for the same service")
        for env, path in sorted(files.items()):
            values = load_values(root, path, f)
            if values is None:
                continue
            loaded[path] = values
            for keys in UNSAFE_KEYS:
                cur = values
                for k in keys:
                    cur = cur.get(k) if isinstance(cur, dict) else None
                if cur not in (None, ""):
                    f.add("unsafe-override", path, f"{'.'.join(keys)} must not be set: the chart derives names from the service folder")
            image = values.get("image")
            digest = image.get("digest") if isinstance(image, dict) else None
            if not (isinstance(digest, str) and DIGEST_RE.match(digest)):
                f.add("values", path, "image.digest must be an immutable digest sha256:<64 hex characters>")
    return loaded


# ------------------------------------------------- ApplicationSet simulation ---

def read_applicationsets(root, f):
    sets = []
    d = os.path.join(root, "argocd", "applicationsets")
    for name in sorted(os.listdir(d)) if os.path.isdir(d) else []:
        if not name.endswith(".yaml"):
            continue
        path = f"argocd/applicationsets/{name}"
        try:
            with open(os.path.join(d, name), encoding="utf-8") as fh:
                docs = [x for x in yaml.safe_load_all(fh) if x]
        except yaml.YAMLError as e:
            f.add("applicationset", path, f"not valid YAML ({e.__class__.__name__})")
            continue
        for o in docs:
            spec = o.get("spec") or {}
            name_tmpl = ((spec.get("template") or {}).get("metadata") or {}).get("name", "")
            patterns = [fl.get("path", "") for g in spec.get("generators") or [] for fl in (g.get("git") or {}).get("files") or []]
            sets.append((path, (o.get("metadata") or {}).get("name"), name_tmpl, patterns))
    if not sets:
        f.add("applicationset", "argocd/applicationsets", "no ApplicationSets found to simulate")
    return sets


def match_legacy(pattern, path):
    # Argo CD's default ("old") matching runs git ls-files with the pattern as a
    # pathspec, where "*" also matches "/" (verified with git; Argo CD v3.6.6
    # util/git/client.go LsFiles).
    return fnmatch.fnmatchcase(path, pattern)


def match_strict(pattern, path):
    # With applicationsetcontroller.enable.new.git.file.globbing, Argo CD uses
    # doublestar, where "*" never crosses "/". Only "*" and "?" patterns are
    # simulated; anything else is reported instead of guessed.
    p, s = pattern.split("/"), path.split("/")
    return len(p) == len(s) and all(fnmatch.fnmatchcase(b, a) for a, b in zip(p, s))


def render_name(tmpl, path):
    directory = path.rsplit("/", 1)[0]
    segments = directory.split("/")

    def sub(m):
        if m.group(2) is not None:
            i = int(m.group(2))
            return segments[i] if i < len(segments) else "\0"
        return {"basename": segments[-1], "path": directory, "filename": path.rsplit("/", 1)[1]}[m.group(3)]
    out = TOKEN_RE.sub(sub, tmpl)
    return None if "{{" in out or "\0" in out else out


def check_generated_apps(root, sets, f):
    files = []
    base = os.path.join(root, "services")
    for dirpath, _, filenames in os.walk(base):
        files += [rel(root, os.path.join(dirpath, n)) for n in filenames]
    for mode, match in (("default", match_legacy), ("strict", match_strict)):
        owners = {}
        for setfile, setname, tmpl, patterns in sets:
            unsupported = [p for p in patterns if "**" in p or "[" in p or "{" in p]
            if mode == "default":
                for pat in unsupported:
                    f.add("applicationset", setfile, f"pattern {pat!r} is not supported by this simulation")
            patterns = [p for p in patterns if p not in unsupported]
            matched = sorted({p for p in files for pat in patterns if match(pat, p)})
            for p in matched:
                app = render_name(tmpl, p)
                if app is None:
                    f.add("applicationset", setfile, f"cannot simulate the name template {tmpl!r} for {p}")
                    continue
                owners.setdefault(app, []).append(f"{p} ({setname})")
        for app, srcs in sorted(owners.items()):
            if len(srcs) > 1:
                f.add("duplicate-app", srcs[0], f"Application {app} would be generated {len(srcs)} times with {mode} "
                      f"file matching, from {', '.join(srcs)}; Argo CD then stops updating all of them")


# ----------------------------------------------------------------- render ---

def helm_render(helm, root, squad, service, env, path, f):
    cmd = [helm, "template", service, os.path.join(root, "charts", "service"),
           "--namespace", f"{squad}-{env}", "-f", os.path.join(root, path)]
    p = subprocess.run(cmd, capture_output=True, text=True)
    if p.returncode:
        last = (p.stderr.strip().splitlines() or ["no output"])[-1]
        f.add("render", path, f"helm template failed: {last[:200]}")
        return None
    return [d for d in yaml.safe_load_all(p.stdout) if d]


def owned_host(host, squad, env):
    suffix = f".{squad}.dev.{DOMAIN}" if env == "dev" else f".{squad}.{DOMAIN}"
    return isinstance(host, str) and host.endswith(suffix) and bool(LABEL_RE.match(host[: -len(suffix)]))


def check_exposure(obj, squad, env, path, f):
    kind = obj.get("kind", "")
    md = obj.get("metadata") or {}
    spec = obj.get("spec") or {}
    where = f"{kind}/{md.get('name', '')}"
    annotations = md.get("annotations") or {}
    if kind == "Service":
        if spec.get("type", "ClusterIP") != "ClusterIP":
            f.add("exposure", path, f"{where} is type {spec.get('type')}; Services must be ClusterIP (use the traefik Ingress)")
        for field in LB_FIELDS:
            if spec.get(field):
                f.add("exposure", path, f"{where} sets spec.{field}, which is not allowed")
        for key in sorted(annotations):
            if key.startswith(LB_ANNOTATIONS):
                f.add("exposure", path, f"{where} has load balancer annotation {key}")
    elif kind == "Ingress":
        if spec.get("ingressClassName") != "traefik":
            f.add("exposure", path, f"{where} must set ingressClassName traefik")
        for key in sorted(annotations):
            if key == "kubernetes.io/ingress.class" or key.startswith("external-dns.alpha.kubernetes.io/"):
                f.add("exposure", path, f"{where} has annotation {key}, which is not allowed")
        if spec.get("defaultBackend"):
            f.add("exposure", path, f"{where} sets defaultBackend, which is not allowed")
        rules = spec.get("rules") or []
        hosts = [r.get("host") for r in rules] + [h for t in spec.get("tls") or [] for h in (t.get("hosts") or [])]
        want = f"<service>.{squad}.dev.{DOMAIN}" if env == "dev" else f"<service>.{squad}.{DOMAIN}"
        if not rules:
            f.add("exposure", path, f"{where} has no rules")
        for host in hosts:
            if not owned_host(host, squad, env):
                f.add("exposure", path, f"{where} host {host!r} is not owned by {squad} in {env} (expected {want})")


# Pod Security Standards, "restricted" level (which includes "baseline"):
# https://kubernetes.io/docs/concepts/security/pod-security-standards/#restricted
ALLOWED_VOLUME_TYPES = {
    "configMap", "csi", "downwardAPI", "emptyDir", "ephemeral",
    "persistentVolumeClaim", "projected", "secret",
}
SAFE_SYSCTLS = {
    "kernel.shm_rmid_forced",
    "net.ipv4.ip_local_port_range",
    "net.ipv4.ip_local_reserved_ports",
    "net.ipv4.ip_unprivileged_port_start",
    "net.ipv4.ping_group_range",
    "net.ipv4.tcp_fin_timeout",
    "net.ipv4.tcp_keepalive_intvl",
    "net.ipv4.tcp_keepalive_probes",
    "net.ipv4.tcp_keepalive_time",
    "net.ipv4.tcp_syncookies",
}
ALLOWED_SELINUX_TYPES = {"", "container_t", "container_init_t", "container_kvm_t", "container_engine_t"}
APPARMOR_ANNOTATION = "container.apparmor.security.beta.kubernetes.io/"


def _check_security_options(sc, name, path, f):
    """Settings allowed at both pod and container level: SELinux, AppArmor, Windows."""
    selinux = sc.get("seLinuxOptions") or {}
    if selinux.get("type", "") not in ALLOWED_SELINUX_TYPES:
        f.add("security", path, f"{name} sets SELinux type {selinux.get('type')!r}, which is not allowed")
    for field in ("user", "role"):
        if selinux.get(field):
            f.add("security", path, f"{name} sets seLinuxOptions.{field}, which is not allowed")
    apparmor = (sc.get("appArmorProfile") or {}).get("type")
    if apparmor not in (None, "RuntimeDefault", "Localhost"):
        f.add("security", path, f"{name} sets AppArmor profile {apparmor!r}, which is not allowed")
    if (sc.get("windowsOptions") or {}).get("hostProcess"):
        f.add("security", path, f"{name} sets windowsOptions.hostProcess, which is not allowed")


def check_pod_security(obj, path, f):
    """Refuse a rendered Deployment that does not meet the "restricted" Pod Security Standard.

    The chart sets the restricted settings by default (TEAMBRAVO-103); this
    catches a service's values that weaken them, or that add something the
    standard forbids, before Argo CD tries to sync. It checks every control
    the chart lets values reach, so the squad namespaces can enforce
    "restricted" without breaking deployments that passed CI.
    """
    if obj.get("kind") != "Deployment":
        return
    where = f"Deployment/{(obj.get('metadata') or {}).get('name', '')}"
    template = (obj.get("spec") or {}).get("template") or {}
    pod = template.get("spec") or {}
    psc = pod.get("securityContext") or {}

    for field in ("hostNetwork", "hostPID", "hostIPC"):
        if pod.get(field):
            f.add("security", path, f"{where} sets {field}, which is not allowed")

    for volume in pod.get("volumes") or []:
        volume = volume or {}
        types = set(volume) - {"name"}
        not_allowed = sorted(types - ALLOWED_VOLUME_TYPES)
        if not_allowed:
            f.add("security", path, f"{where} volume {volume.get('name', '')} uses "
                  f"{', '.join(not_allowed)}, which is not allowed (allowed: "
                  f"{', '.join(sorted(ALLOWED_VOLUME_TYPES))})")

    for sysctl in psc.get("sysctls") or []:
        if (sysctl or {}).get("name") not in SAFE_SYSCTLS:
            f.add("security", path, f"{where} sets sysctl {(sysctl or {}).get('name')!r}, which is not allowed")

    _check_security_options(psc, where, path, f)

    annotations = (template.get("metadata") or {}).get("annotations") or {}
    for key, value in annotations.items():
        if key.startswith(APPARMOR_ANNOTATION) and value != "runtime/default" and not str(value).startswith("localhost/"):
            f.add("security", path, f"{where} sets AppArmor annotation {key}={value!r}, which is not allowed")

    containers = ((pod.get("containers") or []) + (pod.get("initContainers") or [])
                  + (pod.get("ephemeralContainers") or []))
    for c in containers:
        sc = c.get("securityContext") or {}
        name = f"{where} container {c.get('name', '')}"
        non_root = sc.get("runAsNonRoot", psc.get("runAsNonRoot"))
        if non_root is not True:
            f.add("security", path, f"{name} must run as non-root (runAsNonRoot: true)")
        if sc.get("runAsUser", psc.get("runAsUser")) == 0:
            f.add("security", path, f"{name} must not run as user 0")
        seccomp = (sc.get("seccompProfile") or psc.get("seccompProfile") or {}).get("type")
        if seccomp not in ("RuntimeDefault", "Localhost"):
            f.add("security", path, f"{name} needs seccompProfile RuntimeDefault")
        if sc.get("privileged"):
            f.add("security", path, f"{name} must not be privileged")
        if sc.get("allowPrivilegeEscalation") is not False:
            f.add("security", path, f"{name} must set allowPrivilegeEscalation: false")
        caps = sc.get("capabilities") or {}
        if "ALL" not in (caps.get("drop") or []):
            f.add("security", path, f"{name} must drop ALL capabilities")
        added = [cap for cap in caps.get("add") or [] if cap != "NET_BIND_SERVICE"]
        if added:
            f.add("security", path, f"{name} adds capabilities {added}, which is not allowed")
        if sc.get("procMount") not in (None, "Default"):
            f.add("security", path, f"{name} sets procMount {sc.get('procMount')!r}, which is not allowed")
        _check_security_options(sc, name, path, f)
        for port in c.get("ports") or []:
            if (port or {}).get("hostPort"):
                f.add("security", path, f"{name} uses hostPort {port['hostPort']}, which is not allowed")


def check_render(helm, root, services, loaded, f):
    owners = {}
    for (squad, service), files in sorted(services.items()):
        for env, path in sorted(files.items()):
            if path not in loaded or not SERVICE_RE.match(service):
                continue
            ns = f"{squad}-{env}"
            objs = helm_render(helm, root, squad, service, env, path, f)
            if objs is None:
                continue
            sas = set()
            deployments = []
            for o in objs:
                group = o.get("apiVersion", "").rpartition("/")[0]
                kind = o.get("kind", "")
                md = o.get("metadata") or {}
                name = md.get("name", "")
                if (group, kind) not in ALLOWED_KINDS:
                    f.add("render", path, f"renders {kind} ({group or 'core'}), which the AppProjects do not allow")
                check_exposure(o, squad, env, path, f)
                check_pod_security(o, path, f)
                if md.get("namespace") not in (None, ns):
                    f.add("render", path, f"{kind}/{name} sets namespace {md.get('namespace')}, not {ns}")
                owners.setdefault((ns, group, kind, name), []).append(path)
                if kind == "ServiceAccount":
                    sas.add(name)
                if kind == "Deployment":
                    deployments.append(o)
            for dep in deployments:
                sa = (((dep.get("spec") or {}).get("template") or {}).get("spec") or {}).get("serviceAccountName", "default")
                if sa not in sas:
                    f.add("unsafe-override", path, f"Deployment uses ServiceAccount {sa!r}, which this service does not create")
    for (ns, group, kind, name), paths in sorted(owners.items()):
        if len(paths) > 1:
            f.add("duplicate-resource", paths[0], f"{kind}/{name} in {ns} is rendered by {len(paths)} services: {', '.join(paths)}")


def check_namespaces_match(root, f):
    """The squad list here must be the squads in platform/namespaces."""
    d = os.path.join(root, "platform", "namespaces")
    found = set()
    for name in sorted(os.listdir(d)) if os.path.isdir(d) else []:
        if name.endswith(".yaml"):
            with open(os.path.join(d, name), encoding="utf-8") as fh:
                for o in yaml.safe_load_all(fh):
                    if o and o.get("kind") == "Namespace":
                        found.add(o["metadata"]["name"])
    want = {f"{s}-{e}" for s in SQUADS for e in ENVS}
    if found != want:
        f.add("layout", "platform/namespaces", f"the squad namespaces differ from this tool's squad list: {sorted(found ^ want)}")


def main(argv):
    ap = argparse.ArgumentParser(description="Check the services/ layout of golden-path-gitops.")
    ap.add_argument("root")
    ap.add_argument("--helm", default="helm")
    ap.add_argument("--no-render", action="store_true", help="skip the Helm render checks")
    args = ap.parse_args(argv[1:])
    root = os.path.abspath(args.root)
    if not os.path.isdir(os.path.join(root, "charts", "service")):
        print(f"error: {root} is not a golden-path-gitops checkout", file=sys.stderr)
        return 2
    f = Findings()
    check_namespaces_match(root, f)
    services = walk_services(root, f)
    check_names(services, f)
    loaded = check_values(root, services, f)
    check_generated_apps(root, read_applicationsets(root, f), f)
    if args.no_render:
        print("note: render checks skipped (--no-render)")
    else:
        try:
            subprocess.run([args.helm, "version", "--short"], capture_output=True, check=True)
        except (OSError, subprocess.CalledProcessError):
            print(f"error: Helm ({args.helm}) is not available; use --no-render to skip the render checks", file=sys.stderr)
            return 2
        check_render(args.helm, root, services, loaded, f)
    for code, where, msg in f.items:
        print(f"ERROR [{code}] {where}: {msg}")
    count = sum(len(v) for v in services.values())
    print(f"{len(services)} service(s), {count} values file(s) checked; {len(f.items)} finding(s)")
    return 1 if f.items else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
