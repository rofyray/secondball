"""User-facing local entry points."""
import argparse
import json
from pathlib import Path
import sys

from .storage import output_folder, read, save

COMMANDS = {
    "demo": "Generate a sample report from synthetic tracking data.",
    "audit": "Check local match files and show which records align.",
    "develop": "Compare models on development matches and save the frozen model settings.",
    "final": "Score the reserved matches using the frozen development run.",
    "report": "Rebuild the report from saved forecasts.",
}


def parser():
    root = argparse.ArgumentParser(prog="secondball",description="Compare five-second regain forecasts with and without estimated player positions.")
    commands = root.add_subparsers(dest="command",required=True)
    for name, purpose in COMMANDS.items():
        cmd = commands.add_parser(name, help=purpose, description=purpose)
        cmd.add_argument("--out", type=Path, required=True, help="Folder for the new output.")
        if name in ("audit","develop","final"):
            cmd.add_argument("--matches", type=Path, required=True, help="Folder containing your local match files.")
        if name in ("final","report"):
            cmd.add_argument("--run", type=Path, required=True, help="Folder containing a saved SecondBall run.")
        if name=="audit":
            cmd.add_argument("--match",help="Audit this match only.")
        if name in ("develop","final"):
            cmd.add_argument("--audit",type=Path,help="Reuse a saved bulk audit after verifying its input hashes.")
        if name=="develop":
            cmd.add_argument("--config",type=Path,required=True,help="Settings for eligibility, match splits, features and scoring.")
    return root


def audit(args):
    from . import native
    print(f"Checking match files in {args.matches}.", flush=True)
    paths = native.discover(args.matches)
    if not paths or args.match and args.match not in paths:
        raise ValueError(f"No matching exports found in {args.matches}. Check the match ID and folder path.")
    keys = [args.match] if args.match else sorted(paths)
    with output_folder(args.out) as stage:
        records = []
        for mid in keys:
            record = native.audit(paths[mid], detail=bool(args.match))
            records.append(record)
            status = "Eligible for this split" if record["eligible"] else "Excluded"
            notes = " ".join(record.get("reasons", []))
            names = record.get("team_names") or {}
            teams = [names.get(str(record.get(side))) for side in ("home", "away")]
            fixture = f" ({teams[0]} vs {teams[1]})" if all(teams) else ""
            print(f"{mid}{fixture}: {status}. {notes}".rstrip(), flush=True)
        save(stage/"audit.json",{"schema_version":1,"matches":records})
    n = sum(r["eligible"] for r in records)
    print(f"Match audit saved to {args.out/'audit.json'}. Eligible matches: {n} of {len(keys)}.")
    if not n:
        raise ValueError(f"No files qualified. Review {args.out/'audit.json'}.")


def saved_run(path):
    """Fail with one recovery message when a saved run cannot be opened."""
    try:
        if "outputs" in read(path/"run.json"):
            return
    except (OSError, ValueError):
        pass
    raise ValueError(f"Could not read the saved run at {path}. Check that its manifest and listed outputs are present.")


def main(argv=None):
    args = parser().parse_args(argv)
    try:
        if args.command=="audit":
            audit(args)
            return 0
        from . import workflow
        if args.command=="demo":
            workflow.demo(args.out)
            print(f"Sample report ready. Open {args.out/'report.html'}. The players and outcomes in this example are synthetic.")
            print(f"Turnover rows: {args.out/'turnovers.csv'}. Run details: {args.out/'run.json'}.")
            return 0
        elif args.command=="report":
            saved_run(args.run)
            workflow.rebuild(args.run,args.out)
        else:
            if args.command=="final" and not (args.run/"freeze.json").is_file():
                raise ValueError(f"No frozen development run found in {args.run}. Run secondball develop before scoring the reserved matches.")
            source = workflow.NativeSource(args.matches,args.audit)
            if args.command=="develop":
                config = workflow.validate_config(read(args.config))
                print(f"Comparing six model configurations on {len(workflow.split(source,config))} development matches.",flush=True)
                result=workflow.develop(source,config,args.out)
                print(f"Development run saved to {args.out}. Model family: {result['family']}. Reserved matches: {', '.join(config['holdout'])}.")
            else:
                print(f"Scoring reserved matches with the settings saved in {args.run}.",flush=True)
                workflow.final(source,args.run,args.out)
                print(f"Final comparison saved to {args.out}. Paired turnovers: {read(args.out/'results.json')['groups']['overall'][0]['n']}.")
        print(f"Open {args.out/'report.html'}. Turnover rows: {args.out/'turnovers.csv'}. Run details: {args.out/'run.json'}.")
    except PermissionError as error:
        blocked = Path(error.filename or args.out).absolute()
        target = args.out.absolute()
        if blocked.parent == target.parent or target in blocked.parents:
            print(f"Could not save {target.name} in {target.parent}. Check free space and write permission, then retry.", file=sys.stderr)
        else:
            print(f"Cannot access {blocked}. Check folder permissions, then retry.", file=sys.stderr)
        return 1
    except (OSError,ValueError,KeyError,TypeError) as error:
        print(f"SecondBall: {error}",file=sys.stderr)
        return 1
    return 0


if __name__=="__main__":
    raise SystemExit(main())
