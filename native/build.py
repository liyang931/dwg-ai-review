"""Build only from two pinned archives and an operator-installed .NET 10 SDK. No network."""
import argparse
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import shutil
import subprocess
import tempfile
import zipfile

HERE = Path(__file__).resolve().parent
AC = "32185cbea2a697a1ff985798fc9318f902a9e592"
CS = "a6505ab24bb45eac91e912179b2049136b7e88af"
FILES = ("ACadSharp.dll", "DwgEvidence.deps.json", "DwgEvidence.dll", "DwgEvidence.runtimeconfig.json")


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def unpack(path, dest, name, commit, expected):
    if sha(path) != expected:
        raise SystemExit("Archive SHA-256 mismatch: " + name)
    with zipfile.ZipFile(path) as z:
        for item in z.infolist():
            parts = PurePosixPath(item.filename).parts
            if item.is_dir():
                continue
            if not parts or parts[0] != name + "-" + commit or ".." in parts or "\\" in item.filename:
                raise SystemExit("Unexpected archive layout")
            rel = "/".join(parts[1:])
            if name == "ACadSharp" and not (rel.startswith("src/ACadSharp/") or rel in
                    {"src/Directory.Build.props", "src/ACadSharp.snk", "README.md", "LICENSE"}):
                continue
            dst = dest / rel
            dst.parent.mkdir(exist_ok=True, parents=True)
            with z.open(item) as src, dst.open("xb") as out:
                shutil.copyfileobj(src, out)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("acadsharp", type=Path)
    parser.add_argument("csutilities", type=Path)
    args = parser.parse_args()
    target = HERE / "runtime"
    if target.exists():
        raise SystemExit("Use a fresh trusted checkout; refusing to overwrite native/runtime")
    with tempfile.TemporaryDirectory(prefix="dwg-reader-") as tmp:
        root = Path(tmp)
        ac, reader = root / "ac", root / "reader"
        unpack(args.acadsharp, ac, "ACadSharp", AC,
               "52513729d03c30587dff3dbf1486a312a14675a874d32c62a04946617749be4e")
        unpack(args.csutilities, ac / "src/CSUtilities", "CSUtilities", CS,
               "d3c7cdfccce20395ea0ac1f99a8bfc7bbc747582bf035b933190f8caf4e6beaa")
        reader.mkdir()
        for name in ("DwgEvidence.csproj", "Program.cs"):
            shutil.copy2(HERE / name, reader / name)
        (root / "empty").mkdir()
        (root / "NuGet.Config").write_text("<configuration><packageSources><clear/></packageSources></configuration>")
        env = dict(os.environ, DOTNET_CLI_TELEMETRY_OPTOUT="1", DOTNET_NOLOGO="1",
                   DOTNET_SKIP_FIRST_TIME_EXPERIENCE="1", DOTNET_GENERATE_ASPNET_CERTIFICATE="false",
                   DOTNET_CLI_WORKLOAD_UPDATE_NOTIFY_DISABLE="true", DOTNET_CLI_HOME=tmp,
                   NUGET_PACKAGES=str(root / "packages"))
        subprocess.run(["dotnet", "build", "-c", "Release", "-p:TargetFrameworks=net10.0",
                        "-p:GeneratePackageOnBuild=false", "-p:NuGetAudit=false",
                        "-p:RestoreSources=" + str(root / "empty"), "-p:UseSharedCompilation=false",
                        "-clp:ErrorsOnly"], cwd=reader, env=env, check=True, timeout=300)
        binary = reader / "bin/Release/net10.0"
        hashes = {name: sha(binary / name) for name in FILES}
        target.mkdir()
        for name in FILES:
            shutil.copy2(binary / name, target / name)
        (target / "build.json").write_text(json.dumps(
            {"acadsharp": AC, "csutilities": CS, "files": hashes}, indent=2), encoding="ascii")
        print("Local reader built; fingerprint:", hashes["DwgEvidence.dll"])


if __name__ == "__main__":
    main()
