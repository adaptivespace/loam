"""Stand-in for `docker compose … config` in tests/test_scripts.py (see tests/fake_bin/docker), run in the checkout. It
reads the files as compose does, for what the scripts look at: the -f files, else compose.yml and the first override file there is; a
key twice in one mapping refused; each file merged onto the ones before (a mapping key by key; labels,
environment and a service's networks as mappings; any other list with the new items added; `!reset` dropping a key,
`!override` replacing it); the services of the active profiles (--profile) and those with none; env_file's variables in
the environment; and the networks' names (a network's own `name`, its key when external, else the project's prefix,
checkout_). `default` is there when a service names it. Values are never interpolated, as with --no-interpolate. Not
compose: no other normalisation, no validation beyond undefined networks."""

import os
import sys

import yaml

OVERRIDES = ("compose.override.yml", "compose.override.yaml", "docker-compose.override.yml", "docker-compose.override.yaml")
AS_MAPPING = ("labels", "environment", "networks")  # compose turns their list form into a mapping before it merges


class Reset:
    pass


class Override:
    def __init__(self, value):
        self.value = value


class Loader(yaml.SafeLoader):
    def construct_mapping(self, node, deep=False):  # a key twice in one mapping is an error, as in compose's yaml.v3
        keys = [self.construct_object(key, deep=True) for key, _ in node.value]
        for key in keys:
            if keys.count(key) > 1:
                sys.exit(f"yaml: line {node.start_mark.line + 1}: mapping key \"{key}\" already defined")
        return super().construct_mapping(node, deep)


def _tagged(kind):
    def construct(loader, node):
        value = (loader.construct_sequence(node, deep=True) if isinstance(node, yaml.SequenceNode) else
                 loader.construct_mapping(node, deep=True) if isinstance(node, yaml.MappingNode) else loader.construct_scalar(node))
        return Reset() if kind == "reset" else Override(value)
    return construct


Loader.add_constructor("!reset", _tagged("reset"))
Loader.add_constructor("!override", _tagged("override"))


def mapping(key, value):
    if key in AS_MAPPING and isinstance(value, list):
        return dict((item, None) if key == "networks" else (item.partition("=")[0], item.partition("=")[2] or None) for item in value)
    return value


def merge(base, over, key=None):
    base, over = mapping(key, base), mapping(key, over)
    if isinstance(base, dict) and isinstance(over, dict):
        out = dict(base)
        for k, v in over.items():
            if isinstance(v, Reset):
                out.pop(k, None)
            elif isinstance(v, Override):
                out[k] = mapping(k, v.value)
            else:
                out[k] = merge(out[k], v, k) if k in out else mapping(k, v)
        return out
    if isinstance(base, list) and isinstance(over, list):
        return base + [item for item in over if item not in base]
    return over


def main(args: list[str]) -> None:
    profiles = {args[i + 1] for i, a in enumerate(args) if a == "--profile"}
    files = [args[i + 1] for i, a in enumerate(args) if a == "-f"] or ["compose.yml", *[f for f in OVERRIDES if os.path.exists(f)][:1]]
    config: dict = {}
    for f in files:
        with open(f) as stream:
            config = merge(config, yaml.load(stream, Loader) or {})  # noqa: S506: SafeLoader with two more tags
    services = {name: {k: mapping(k, v) for k, v in service.items()}
                for name, service in (config.get("services") or {}).items()
                if not service.get("profiles") or profiles & set(service["profiles"])}
    for service in services.values():  # env_file's lines go into the environment, which wins: .env's secrets too
        listed = service.get("env_file") or []
        for path in [listed] if isinstance(listed, str) else listed:
            with open(path) as stream:
                lines = dict(line.rstrip("\n").partition("=")[::2] for line in stream if "=" in line and not line.startswith("#"))
            service["environment"] = {**{k: v.strip("'\"") for k, v in lines.items()}, **(service.get("environment") or {})}
    networks = dict(config.get("networks") or {})
    for name, service in services.items():
        for n in service.get("networks") or {}:
            if n == "default":
                networks.setdefault("default", {})
            elif n not in networks:
                sys.exit(f'service "{name}" refers to undefined network {n}: invalid compose project')
    networks = {k: {**(v or {}), "name": (v or {}).get("name") or (k if (v or {}).get("external") else f"checkout_{k}")}
                for k, v in networks.items()}
    volumes = {k: {**(v or {}), "name": (v or {}).get("name") or f"checkout_{k}"} for k, v in (config.get("volumes") or {}).items()}
    yaml.safe_dump({"name": "checkout", "services": services, "networks": networks, "volumes": volumes}, sys.stdout)


if __name__ == "__main__":
    main(sys.argv[1:])
