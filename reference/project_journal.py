"""Project provider journal shares the durable acceptance protocol, not the old schema."""
from execution_journal import Journal
from project_manifest import validate_manifest, make_result

class ProjectJournal(Journal):
    filename="project.sqlite3"
    validate=staticmethod(validate_manifest)
    make=staticmethod(make_result)
