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
