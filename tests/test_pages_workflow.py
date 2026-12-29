import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PAGES = ROOT / ".github" / "workflows" / "pages.yml"
DISPATCH = ROOT / ".github" / "workflows" / "pages-dispatch.yml"


def read_workflow(path):
    # Strip YAML full-line comments so commented-out directives cannot pass checks.
    lines = path.read_text(encoding="utf-8").splitlines()
    return "\n".join(line for line in lines if not line.lstrip().startswith("#"))


def top_level_block(text, name):
    lines = text.splitlines()
    for index, line in enumerate(lines):
        if line.rstrip() == f"{name}:":
            block = []
            for following in lines[index + 1:]:
                if following and not following.startswith((" ", "\t")):
                    break
                block.append(following)
            return "\n".join(block)
    raise AssertionError(f"missing top-level block {name}")


def job_block(text, name):
    lines = text.splitlines()
    marker = f"  {name}:"
    for index, line in enumerate(lines):
        if line.rstrip() == marker:
            block = [line]
            for following in lines[index + 1:]:
                if following and not following.startswith("    "):
                    break
                block.append(following)
            return "\n".join(block)
    raise AssertionError(f"missing job {name}")


def run_lines(text):
    return [line.strip() for line in text.splitlines() if line.strip().startswith("run:")]


class TestPagesWorkflows(unittest.TestCase):
    def test_pages_dispatcher_targets_default_branch(self):
        text = read_workflow(DISPATCH)
        triggers = top_level_block(text, "on")
        self.assertIn("release:", triggers)
        self.assertIn("- published", triggers)
        self.assertIn("- edited", triggers)
        self.assertIn("tags:", triggers)
        self.assertIn('- "*"', triggers)
        self.assertIn('- "!*-*"', triggers)
        self.assertNotIn("branches:", triggers)
        self.assertNotIn("workflow_dispatch:", triggers)
        self.assertIn("github.event_name != 'release' ||", text)
        self.assertIn("github.event.release.prerelease == false", text)
        self.assertIn("!contains(github.event.release.tag_name, '-')", text)
        permissions = top_level_block(text, "permissions")
        self.assertIn("actions: write", permissions)
        self.assertNotIn("pages: write", permissions)
        self.assertNotIn("id-token: write", permissions)
        self.assertNotIn("contents: write", permissions)
        self.assertIn("REPOSITORY: ${{ github.repository }}", text)
        self.assertIn("DEFAULT_BRANCH: ${{ github.event.repository.default_branch }}", text)
        self.assertNotIn("${{ github.ref", text)
        self.assertNotIn("actions/checkout", text)
        self.assertNotIn("environment:", text)
        commands = run_lines(text)
        self.assertEqual(len(commands), 1)
        self.assertNotIn("${{", commands[0])
        self.assertIn('gh workflow run pages.yml --repo "$REPOSITORY" --ref "$DEFAULT_BRANCH"', commands[0])

    def test_pages_deploy_workflow_uses_current_branch_checkout(self):
        text = read_workflow(PAGES)
        triggers = top_level_block(text, "on")
        self.assertIn("branches:", triggers)
        self.assertIn("- master", triggers)
        self.assertIn("workflow_dispatch:", triggers)
        self.assertNotIn("release:", triggers)
        self.assertNotIn("tags:", triggers)
        permissions = top_level_block(text, "permissions")
        self.assertIn("contents: read", permissions)
        self.assertIn("pages: write", permissions)
        self.assertIn("id-token: write", permissions)
        self.assertNotIn("actions: write", permissions)
        build = job_block(text, "build")
        self.assertIn("if: github.ref_type == 'branch'", build)
        self.assertIn("if: github.ref_type == 'branch'", job_block(text, "deploy"))
        self.assertNotIn("fetch-depth", text)
        self.assertNotIn("ref:", text)
        self.assertNotIn("docs-src", text)
        self.assertNotIn("steps.docs.outputs.tag", text)
        self.assertNotIn("git tag", text)
        self.assertNotIn("DOCS_DIR", text)
        self.assertIn("./autogen.sh --prefix=/usr --enable-gtk-doc", build)
        self.assertIn("cp -a docs/reference/html website/_site/docs/reference/", build)
        self.assertIn("python3 scripts/releases-data.py", build)
        self.assertIn("--out website/_data/releases.json", build)
        self.assertIn("bundle exec jekyll build", build)


if __name__ == "__main__":
    unittest.main()
