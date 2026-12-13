"""Generate an isolated Iommu source tree with the UniFA browser wired in."""
from pathlib import Path
import argparse
import hashlib
import shutil

ADAPTER = """
type desktopFiles struct {
    root, dir string
    visible int
    unifa.Browser
}
func newDesktopFiles() *desktopFiles {
    b := &desktopFiles{root:"/state", visible:1}
    if mounted() {
        b.Root=b.root
        b.Refresh()
    } else { b.Message="STATE DISK NOT MOUNTED" }
    return b
}
func(b *desktopFiles) move(down bool, rows int){
    delta:=-1
    if down {delta=1}
    b.Move(delta,rows)
}
func(b *desktopFiles) enter(){ b.Enter() }
func(b *desktopFiles) up(){ b.Back(b.visible) }
func(b *desktopFiles) click(i int){
    n:=b.Offset+i
    if i<0 || n>=len(b.Rows){return}
    if n==b.Selected {b.Enter()} else {b.Move(n-b.Selected,b.visible)}
}
"""

def replace(s, old, new):
    if s.count(old) != 1:
        raise ValueError(f"Unsupported Iommu layout near {old!r}")
    return s.replace(old, new)

def stage(source, dest):
    if dest.is_symlink() or dest.exists() or source.resolve() in dest.resolve().parents:
        raise ValueError("Choose a new directory outside the source tree")
    src = source / "src"
    code = (src / "workspace.go").read_text()
    desktop = (src / "desktop.go").read_text()
    expected = ("0796d70f6318c7ba1d373f35e4aa11ab0dddc5996de6ca5cae6850b83e25b833",
                "ec4204233d2e048b382c947053ac048f5cd7e1a32aee8dcfec6a809e16e219cd")
    if tuple(hashlib.sha256(text.rstrip().encode()).hexdigest()
             for text in (code, desktop)) != expected:
        raise ValueError("Iommu desktop changed. Review the adapter before staging.")
    start = code.index("type desktopFiles struct")
    end = code.index("func drawWorkspace(", start)
    if code[start:end].count("func") != 6:
        raise ValueError("Unexpected browser methods")
    code = code[:start] + ADAPTER + code[end:]
    for old, new in [
        ('"path/filepath"', '"iommu/unifa"'),
        ("b.dir,", "b.Path(),"),
        ("b.entries[j]", "b.Rows[j]"),
        ('kind:="FILE";if e.IsDir(){kind="DIR"}', 'kind:=e.Kind'),
        ("e.Name()", "e.Label"),
        ("l.window.h-76", "l.window.h-88"),
    ]:
        code = replace(code, old, new)
    for old, new in [('entries','Rows'),('selected','Selected'),('offset','Offset'),('message','Message')]:
        code = code.replace('b.'+old, 'b.'+new)
    desktop = replace(desktop, 'case 14:if !legacy&&panel=="Files"', '''
 case 63,64:
    if !legacy && panel=="Files" && !menu && mounted() {
        browser.Root=browser.root
        if ev.code==64 {browser.Hidden=!browser.Hidden}
        browser.Refresh()
        dirty=true
    }
 case 14:if !legacy&&panel=="Files"''')
    if src.is_symlink() or (source / "unifa").exists() or not (source / "go.mod").read_text().startswith("module iommu\n"):
        raise ValueError("Unexpected module structure")
    shutil.copytree(source, dest, symlinks=True, ignore=shutil.ignore_patterns(".git", "dist"))
    (dest / "unifa").mkdir()
    shutil.copyfile(Path(__file__).with_name("adapter_test.go.in"),
                    dest / "src" / "unifa_adapter_test.go")
    for file in Path(__file__).parent.glob("*.go"):
        shutil.copy2(file, dest / "unifa")
    for name, data in [("workspace.go",code),("desktop.go",desktop)]:
        path = dest / "src" / name
        if not path.resolve().is_relative_to(dest.resolve()) or path.is_symlink():
            raise ValueError("Unexpected source link")
        path.write_text(data)

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("dest", type=Path)
    args = parser.parse_args()
    stage(args.source, args.dest)
