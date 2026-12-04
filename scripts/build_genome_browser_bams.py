"""Build sample BAM tracks and exact catalog membership from v4 SAM checkpoints."""
import argparse
import collections
import csv
import gzip
import json
from pathlib import Path
import re
import subprocess
import tempfile

CIGAR = re.compile(r"(\d+)([MIDNSHP=X])")


def aligned_intervals(position, cigar):
    for length, operation in CIGAR.findall(cigar):
        length = int(length)
        if operation in "M=X":
            yield position, position + length - 1
        if operation in "M=XDN":
            position += length


def locus(value):
    chromosome, position, _ = value.split(":")
    return chromosome, int(position)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("catalog", "audit", "checkpoints", "output"):
        parser.add_argument("--" + name, type=Path, required=True)
    parser.add_argument("--samtools", default="samtools")
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    catalog = json.loads(args.catalog.read_text(encoding="utf-8"))
    entries = collections.defaultdict(lambda: collections.defaultdict(list))
    for cluster in catalog:
        for sample in cluster["samples"]:
            entries[sample["sampleId"]][sample["sourceId"]].append((cluster["id"], sample))
    candidates = collections.defaultdict(lambda: collections.defaultdict(set))
    with gzip.open(args.audit, "rt", encoding="utf-8", newline="") as stream:
        for row in csv.DictReader(stream, delimiter="\t"):
            sample, source = row["sample_id"], row["nr_isoform_id"]
            matches = entries.get(sample, {}).get(source, [])
            if row["status"] == "PASS" and len(matches) == 1:
                candidates[sample][row["raw_id"]].add(source)

    manifest = {}
    with tempfile.TemporaryDirectory(prefix="filedb-bam-") as temp:
        filtered = Path(temp) / "candidates.sam"
        for sample, names in sorted(candidates.items()):
            if not re.fullmatch(r"(?:SRR|ERR|DRR)\d+", sample):
                continue
            original = args.checkpoints / sample / f"{sample}.fusion_reads.hg38.sam"
            if not original.is_file():
                continue
            locations = {
                source: tuple(map(locus, matches[0][1]["rnaFusionJunction"].split("->")))
                for source, matches in entries[sample].items() if len(matches) == 1
            }
            observed = collections.defaultdict(int)
            with original.open(encoding="ascii") as raw, filtered.open("w", encoding="ascii") as output:
                for line in raw:
                    if line.startswith("@"):
                        output.write(line)
                        continue
                    name, flag, chrom, position, _, cigar, _ = line.split("\t", 6)
                    if name not in names or int(flag) & (4 | 256):
                        continue
                    blocks = list(aligned_intervals(int(position), cigar))
                    for source in names[name]:
                        for side, (ref, point) in enumerate(locations[source]):
                            if ref == chrom and any(a <= point + 500 and b >= point - 500 for a, b in blocks):
                                observed[source, name] |= 1 << side
                    output.write(line)
            counts = collections.Counter(source for (source, _), mask in observed.items() if mask == 3)
            if not counts:
                continue
            target = args.output / f"{sample}.bam"
            subprocess.run([args.samtools, "sort", "-@", "2", "-m", "256M", "-o", str(target), str(filtered)], check=True)
            subprocess.run([args.samtools, "quickcheck", str(target)], check=True)
            subprocess.run([args.samtools, "index", str(target)], check=True)
            for source, count in counts.items():
                cluster, _ = entries[sample][source][0]
                manifest.setdefault(cluster, {})[sample] = {"file": target.name, "reads": count}
            print(f"{sample}: {len(counts)} matched isoforms", flush=True)

    staged = args.output / "tracks.json.tmp"
    staged.write_text(json.dumps(manifest, separators=(",", ":")), encoding="utf-8")
    staged.replace(args.output / "tracks.json")
    print(f"{len(manifest)} isoforms, {sum(map(len, manifest.values()))} sample selections", flush=True)


if __name__ == "__main__":
    main()
