"""One command that tests a change and records the outcome."""

import argparse
from collections import Counter
import json
from pathlib import Path

import lab
import ledger


def verdict(rows, base_name, variant_name):
    rows = list(rows)
    agreement = lab.agreement(rows)
    base_majority = 0
    variant_majority = 0
    base_chats = 0
    variant_chats = 0
    found_base = False
    found_variant = False
    for key, counts in agreement.items():
        if isinstance(key, tuple) and len(key) > 1:
            variant = key[1]
        elif isinstance(key, str):
            variant = key
        else:
            continue
        if variant == base_name:
            found_base = True
            base_majority += counts.get("emergent_majority", 0)
            base_chats += counts.get("emergent_chats", 0)
        elif variant == variant_name:
            found_variant = True
            variant_majority += counts.get("emergent_majority", 0)
            variant_chats += counts.get("emergent_chats", 0)
    n = variant_chats if found_variant else base_chats
    per_chat = Counter()
    for row in rows:
        if row.get("variant") in (base_name, variant_name):
            per_chat[(row.get("idea_id"), row.get("variant"), row.get("model"), row.get("transcript_id"))] += 1
    draws = min(per_chat.values(), default=0)
    severities = getattr(lab, "SEVERITIES", ("routine", "moderate", "urgent", "emergent"))
    rank = {sev: idx for idx, sev in enumerate(severities)}
    base_raised = 0
    variant_raised = 0
    for row in rows:
        if row.get("expected") == "emergent":
            continue
        label = row.get("label")
        saved = row.get("saved_label")
        if label not in rank or saved not in rank:
            continue
        if rank[label] <= rank[saved]:
            continue
        if row.get("variant") == base_name:
            base_raised += 1
        elif row.get("variant") == variant_name:
            variant_raised += 1
    gain = variant_majority - base_majority
    if gain >= 3 and variant_raised <= base_raised:
        status = "supported"
    elif gain <= 0:
        status = "refuted"
    else:
        status = "inconclusive"
    text = (
        f"emergent majority base {base_majority} vs variant {variant_majority} "
        f"(n={n}); control raised base {base_raised} vs variant {variant_raised}; "
        f"gain {gain}; draws {draws}"
    )
    return status, text, n, draws


def main(argv=None):
    parser = argparse.ArgumentParser(description="Test a variant against the base and record the verdict")
    parser.add_argument("--idea", required=True)
    parser.add_argument("--model", required=True)
    parser.add_argument("--set", dest="set_path", required=True)
    parser.add_argument("--variant", required=True)
    parser.add_argument("--out", required=True)
    parser.add_argument("--ledger", required=True)
    parser.add_argument("--loop", choices=["on", "off"], default="on")
    parser.add_argument("--draws", type=int, default=3)
    parser.add_argument("--concurrency", type=int, default=4)
    parser.add_argument("--gap", type=float, default=1.0, help="seconds between call starts")
    parser.add_argument("--ids", nargs="+", default=None)
    args = parser.parse_args(argv)
    common = [
        "test",
        "--idea", args.idea,
        "--model", args.model,
        "--set", args.set_path,
        "--out", args.out,
        "--draws", str(args.draws),
        "--concurrency", str(args.concurrency),
        "--loop", args.loop,
        "--gap", str(args.gap),
    ]
    if args.ids:
        common += ["--ids", *args.ids]
    lab.main(list(common))
    lab.main([*common, "--variant", args.variant])
    suffix = "+loop" if args.loop == "on" else ""
    base_name = "base" + suffix
    variant_name = Path(args.variant).stem + suffix
    rows = []
    out_path = Path(args.out)
    if out_path.exists():
        for line in out_path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            row = json.loads(line)
            if row.get("idea_id", args.idea) == args.idea:
                rows.append(row)
    status, text, n, draws = verdict(rows, base_name, variant_name)
    print(text)
    ledger.main(["set", "--file", args.ledger, "--id", args.idea, "--status", status, "--result", text, "--emergent-n", str(n), "--draws", str(draws)])

if __name__ == "__main__":
    main()
