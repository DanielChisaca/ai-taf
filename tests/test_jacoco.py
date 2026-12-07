from aitaf.covscan import parse_jacoco_xml

XML = """<?xml version="1.0"?><report name="x">
<package name="org/restncs">
 <class name="org/restncs/Triangle" sourcefilename="Triangle.java">
  <method name="classify" desc="(III)I" line="5">
   <counter type="LINE" missed="2" covered="3"/><counter type="BRANCH" missed="1" covered="3"/>
  </method>
  <method name="isValid" desc="(I)Z" line="20"><counter type="LINE" missed="0" covered="2"/></method>
 </class>
 <sourcefile name="Triangle.java">
  <line nr="6" mi="0" ci="3" mb="0" cb="0"/><line nr="8" mi="2" ci="0" mb="0" cb="0"/>
  <line nr="9" mi="0" ci="2" mb="1" cb="1"/><line nr="21" mi="0" ci="2"/>
 </sourcefile>
 <counter type="LINE" missed="2" covered="5"/><counter type="BRANCH" missed="1" covered="3"/>
 <counter type="METHOD" missed="0" covered="2"/>
</package></report>"""


def test_parse_jacoco_xml_with_sources(tmp_path):
    (tmp_path / "report.xml").write_text(XML)
    src = tmp_path / "src" / "org" / "restncs"
    src.mkdir(parents=True)
    (src / "Triangle.java").write_text("\n".join(f"line {i}" for i in range(1, 30)))
    cov = parse_jacoco_xml(tmp_path / "report.xml", tmp_path / "src")
    assert (cov.line_covered, cov.line_total, cov.branch_covered, cov.branch_total) == (5, 7, 3, 4)
    assert len(cov.uncovered) == 1
    u = cov.uncovered[0]
    assert u.where == "org.restncs.Triangle.classify" and u.lines == [8, 9]
    assert "   8 line 8" in u.snippet


FAKE_CLI = '''#!/usr/bin/env python3
# jacococli simulado: "dump" AÑADE un registro al .exec (como el real) y "report" cuenta los registros.
import sys
a = sys.argv[3:]  # tras "-jar <cli>"
dest = a[a.index("--destfile") + 1] if "--destfile" in a else None
if a[0] == "dump":
    with open(dest, "a") as f:  # el volcado con --reset también crea el fichero
        if "--reset" not in a:
            f.write("probe\\n")
elif a[0] == "report":
    n = len(open(a[1]).read().splitlines())
    xml = a[a.index("--xml") + 1]
    open(xml, "w").write(f'<report name="x"><package name="p"><counter type="LINE" missed="{100 - n}" covered="{n}"/></package></report>')
'''


def test_jacoco_runs_do_not_inherit_previous_exec_files(tmp_path, monkeypatch):
    """Regresión del piloto: dos ejecuciones seguidas sobre la misma carpeta no deben mezclar cobertura."""
    import stat
    from pathlib import Path

    from aitaf.covscan import JacocoBackend

    cli = tmp_path / "fakejava"
    cli.write_text(FAKE_CLI)
    cli.chmod(cli.stat().st_mode | stat.S_IEXEC)
    out = tmp_path / "out"
    out.mkdir()

    def no_unlink(self, *a, **k):  # los ficheros los crea root en el contenedor: el anfitrión no puede borrarlos
        raise PermissionError(13, "Permission denied", str(self))

    monkeypatch.setattr(Path, "unlink", no_unlink)
    for _ in range(2):  # misma carpeta persistente, como infra/out/ncs entre C1, C2, C3 y C4
        b = JacocoBackend(jacococli="cli.jar", classfiles="classes", local_dir=str(out), java=str(cli))
        b.reset()
        assert b.snapshot().line_covered == 1  # con nombres fijos, la segunda ejecución daba 2
        assert b.snapshot().line_covered == 1
        b.reset()  # reinicio antes de repetir la suite: no debe reutilizar un fichero existente
        assert b.snapshot().line_covered == 1
