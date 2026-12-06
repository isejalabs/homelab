#!/usr/bin/env python3
"""Checks that every Namespace under k8s/ declares its Pod Security level.

Each `kind: Namespace` document in a `*.yaml` file under k8s/ (vendored upstream manifests included) must carry the
label `pod-security.kubernetes.io/enforce` with one of the Pod Security Standards levels `privileged`, `baseline` or
`restricted`. A namespace at `privileged` must say why: a YAML comment on the line directly above the label or at the
end of its line. The levels are described in k8s/README.md ("Pod Security level of a namespace").

Without the label a namespace falls back to the cluster default of Talos (enforce `baseline`, `kube-system` exempt),
which works, but leaves the level unstated and lets a new namespace slip through without anyone deciding it.

Usage: scripts/ci/check-namespace-pod-security.py
Takes no arguments; run from the repo root (invoked by the check-sorting CI workflow, needs scripts/ci/requirements.txt
installed). Exits 1 and lists every violation as `file: message`.
"""
import sys
from pathlib import Path

import yaml

LABEL = "pod-security.kubernetes.io/enforce"
LEVELS = ("baseline", "privileged", "restricted")


# Returns the mapping value node for `key` in a MappingNode, or None.
def get(node, key):
    if not isinstance(node, yaml.MappingNode):
        return None
    for k, v in node.value:
        if isinstance(k, yaml.ScalarNode) and k.value == key:
            return v
    return None


# Returns the key node of `key` in a MappingNode (its start mark is the line the label is on), or None.
def get_key(node, key):
    if not isinstance(node, yaml.MappingNode):
        return None
    for k, _ in node.value:
        if isinstance(k, yaml.ScalarNode) and k.value == key:
            return k
    return None


# Whether the label line (0-based `line` in `lines`) has a trailing comment or a comment line directly above it.
def has_reason(lines, line):
    above = lines[line - 1].strip() if line > 0 else ""
    return above.startswith("#") or " #" in lines[line]


# Checks one composed document; appends an error when it is a Namespace without a valid, explained level.
def check_doc(root, lines, doc_path, errors):
    kind = get(root, "kind")
    if not (isinstance(kind, yaml.ScalarNode) and kind.value == "Namespace"):
        return
    labels = get(get(root, "metadata"), "labels")
    value = get(labels, LABEL)
    if not isinstance(value, yaml.ScalarNode):
        errors.append(f"{doc_path}: Namespace has no {LABEL} label (one of {', '.join(LEVELS)})")
        return
    if value.value not in LEVELS:
        errors.append(f"{doc_path}: {LABEL} is '{value.value}', expected one of {', '.join(LEVELS)}")
        return
    if value.value == "privileged" and not has_reason(lines, get_key(labels, LABEL).start_mark.line):
        errors.append(f"{doc_path}: {LABEL} is 'privileged' without a reason, add a comment above the label")


def main():
    files = sorted(p for p in Path("k8s").rglob("*.yaml") if "charts" not in p.parts)
    errors = []
    namespaces = 0
    for path in files:
        text = path.read_text()
        if "Namespace" not in text:
            continue
        try:
            docs = list(yaml.compose_all(text))
        except yaml.YAMLError:
            # Unparseable files (Helm templates etc.) are check-sorting.py's and kustomize-build's business.
            continue
        lines = text.splitlines()
        multi_doc = len(docs) > 1
        for index, doc in enumerate(docs):
            if doc is None:
                continue
            check_doc(doc, lines, f"{path}[doc {index}]" if multi_doc else str(path), errors)
            kind = get(doc, "kind")
            if isinstance(kind, yaml.ScalarNode) and kind.value == "Namespace":
                namespaces += 1
    if errors:
        print("\n".join(errors), file=sys.stderr)
        print(f"\n{len(errors)} Namespace(s) without a valid Pod Security level", file=sys.stderr)
        sys.exit(1)
    print(f"OK: {namespaces} Namespace objects checked, all declare a Pod Security level")


if __name__ == "__main__":
    main()
