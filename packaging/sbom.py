"""Generate an SPDX inventory of the app and direct runtime/build dependencies."""

from datetime import datetime, timezone
import json
import os
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from unifa import DISPLAY_VERSION
from build_appimage import RUNTIME_HASHES, TOOL_HASHES


def package(identifier, name, version, url="NOASSERTION", license_id="NOASSERTION", checksum=None):
    item = {
        "SPDXID": "SPDXRef-" + identifier, "name": name, "versionInfo": version,
        "downloadLocation": url, "filesAnalyzed": False,
        "licenseConcluded": license_id, "licenseDeclared": license_id,
        "copyrightText": "NOASSERTION",
    }
    if checksum:
        item["checksums"] = [{"algorithm": "SHA256", "checksumValue": checksum}]
    return item


def main():
    revision = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()
    arch = os.uname().machine
    created = datetime.fromtimestamp(int(os.environ.get("SOURCE_DATE_EPOCH", "0")), timezone.utc)
    project = "https://github.com/Ketsuneban/UniFA"
    records = [package("UniFA", "UniFA", DISPLAY_VERSION, project + "/archive/" + revision + ".tar.gz", "MIT")]
    links = [{"spdxElementId": "SPDXRef-DOCUMENT", "relationshipType": "DESCRIBES",
              "relatedSpdxElement": "SPDXRef-UniFA"}]
    for name in ("python3", "python3-gi", "gir1.2-gtk-3.0", "python3-pil", "libseccomp2",
                 "python3-tk", "shared-mime-info", "desktop-file-utils"):
        version = subprocess.check_output(["dpkg-query", "-W", "-f=${Version}", name], text=True)
        records.append(package(name, name, version))
        links.append({"spdxElementId": "SPDXRef-UniFA", "relationshipType": "DEPENDS_ON",
                      "relatedSpdxElement": "SPDXRef-" + name})
    for key, project_name, version, hashes in (
            ("AppImageTool", "appimagetool", "1.9.1", TOOL_HASHES),
            ("Type2Runtime", "type2-runtime", "20251108", RUNTIME_HASHES)):
        filename = f"appimagetool-{arch}.AppImage" if key == "AppImageTool" else f"runtime-{arch}"
        url = f"https://github.com/AppImage/{project_name}/releases/download/{version}/{filename}"
        records.append(package(key, project_name, version, url, checksum=hashes[arch]))
        links.append({"spdxElementId": "SPDXRef-UniFA", "relationshipType": "GENERATED_FROM" if key == "Type2Runtime"
                      else "BUILD_DEPENDENCY_OF", "relatedSpdxElement": "SPDXRef-" + key})
        if key == "AppImageTool":
            links[-1]["spdxElementId"], links[-1]["relatedSpdxElement"] = (
                links[-1]["relatedSpdxElement"], links[-1]["spdxElementId"])
    document = {
        "spdxVersion": "SPDX-2.3", "dataLicense": "CC0-1.0", "SPDXID": "SPDXRef-DOCUMENT",
        "name": f"UniFA {DISPLAY_VERSION} ({arch})",
        "documentNamespace": f"{project}/spdx/{revision}/{arch}",
        "creationInfo": {"creators": ["Tool: UniFA packaging/sbom.py"],
                         "created": created.strftime("%Y-%m-%dT%H:%M:%SZ")},
        "packages": records, "relationships": links,
    }
    Path(sys.argv[1]).write_text(json.dumps(document, indent=2) + "\n")


if __name__ == "__main__":
    main()
