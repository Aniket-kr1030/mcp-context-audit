"""Generate modelled MCP stack fixtures.

Tool names are modelled on widely used public MCP servers (filesystem,
GitHub, Postgres, Brave Search, memory). Descriptions and schemas are
paraphrased and deliberately verbose in the way real servers often are:
long guidance text, examples, defaults, titles, output schemas. These are
not captured live from those servers; they exist so the audit, compression
and benchmark numbers look like a real stacked setup instead of a toy.
"""
from __future__ import annotations

import json
from pathlib import Path

HERE = Path(__file__).parent

VERBOSE = (
    " Use this tool when the user request clearly needs it. Do not use it for "
    "unrelated requests. Returns structured results that should be summarised "
    "for the user rather than pasted verbatim. Note: results may be truncated "
    "when they are very large, in which case narrow the request and call again. "
    "Example: a typical call passes the main argument exactly as the user gave it."
)


def tool(name: str, description: str, properties: dict, required: list[str],
         verbose: bool = True) -> dict:
    props = {}
    for key, (kind, desc) in properties.items():
        spec: dict = {"type": kind, "title": key.replace("_", " ").title(),
                      "description": desc + (" Provide the value exactly as specified "
                                              "by the user where possible." if verbose else "")}
        if kind == "integer":
            spec["default"] = 30
            spec["examples"] = [10, 30, 100]
        if kind == "boolean":
            spec["default"] = False
        props[key] = spec
    entry = {
        "name": name,
        "title": name.replace("_", " ").title(),
        "description": description + (VERBOSE if verbose else ""),
        "inputSchema": {
            "$schema": "http://json-schema.org/draft-07/schema#",
            "type": "object",
            "title": f"{name} arguments",
            "properties": props,
            "required": required,
            "additionalProperties": False,
        },
        "annotations": {"readOnlyHint": name.startswith(("get", "list", "search", "read"))},
    }
    if verbose:
        entry["outputSchema"] = {
            "type": "object",
            "properties": {"result": {"type": "string", "description": "Result payload"}},
        }
    return entry


FILESYSTEM = [
    tool("read_text_file", "Read the complete contents of a text file from the filesystem.",
         {"path": ("string", "Absolute path to the file")}, ["path"]),
    tool("read_media_file", "Read an image or audio file and return it base64 encoded.",
         {"path": ("string", "Absolute path to the media file")}, ["path"]),
    tool("read_multiple_files", "Read several files in one call.",
         {"paths": ("array", "Absolute paths to read")}, ["paths"]),
    tool("write_file", "Write content to a file, replacing any existing content.",
         {"path": ("string", "Absolute path"), "content": ("string", "Full new content")},
         ["path", "content"]),
    tool("edit_file", "Apply line based edits to an existing text file.",
         {"path": ("string", "Absolute path"), "edits": ("array", "Edits to apply"),
          "dry_run": ("boolean", "Preview without writing")}, ["path", "edits"]),
    tool("create_directory", "Create a directory, including parents as needed.",
         {"path": ("string", "Absolute directory path")}, ["path"]),
    tool("list_directory", "List entries in a directory with file and directory markers.",
         {"path": ("string", "Absolute directory path")}, ["path"]),
    tool("list_directory_with_sizes", "List a directory with entry sizes and totals.",
         {"path": ("string", "Absolute directory path"),
          "sort_by": ("string", "Sort order")}, ["path"]),
    tool("directory_tree", "Return a recursive JSON tree of a directory.",
         {"path": ("string", "Absolute directory path")}, ["path"]),
    tool("move_file", "Move or rename a file or directory.",
         {"source": ("string", "Current absolute path"),
          "destination": ("string", "New absolute path")}, ["source", "destination"]),
    tool("search_files", "Search recursively for files matching a glob pattern.",
         {"path": ("string", "Root directory"), "pattern": ("string", "Glob pattern"),
          "exclude_patterns": ("array", "Patterns to exclude")}, ["path", "pattern"]),
    tool("get_file_info", "Get size, timestamps and permissions for a file.",
         {"path": ("string", "Absolute path")}, ["path"]),
    tool("list_allowed_directories", "List the directories this server is allowed to access.",
         {}, []),
]

GITHUB = [
    tool("search_repositories", "Search GitHub repositories by query.",
         {"query": ("string", "Search query"), "per_page": ("integer", "Results per page"),
          "page": ("integer", "Page number")}, ["query"]),
    tool("search_code", "Search code across GitHub repositories.",
         {"query": ("string", "Code search query"), "per_page": ("integer", "Results per page")},
         ["query"]),
    tool("search_issues", "Search issues and pull requests across GitHub.",
         {"query": ("string", "Issue search query"), "per_page": ("integer", "Results per page")},
         ["query"]),
    tool("search_users", "Search GitHub users.",
         {"query": ("string", "User search query"), "per_page": ("integer", "Results per page")},
         ["query"]),
    tool("get_file_contents", "Get the contents of a file or directory in a repository.",
         {"owner": ("string", "Repository owner"), "repo": ("string", "Repository name"),
          "path": ("string", "Path in repo"), "ref": ("string", "Branch or commit")},
         ["owner", "repo", "path"]),
    tool("create_or_update_file", "Create or update a single file in a repository.",
         {"owner": ("string", "Repository owner"), "repo": ("string", "Repository name"),
          "path": ("string", "Path in repo"), "content": ("string", "File content"),
          "message": ("string", "Commit message"), "branch": ("string", "Branch name")},
         ["owner", "repo", "path", "content", "message"]),
    tool("push_files", "Push several files in one commit.",
         {"owner": ("string", "Repository owner"), "repo": ("string", "Repository name"),
          "branch": ("string", "Branch name"), "files": ("array", "Files to push"),
          "message": ("string", "Commit message")}, ["owner", "repo", "branch", "files", "message"]),
    tool("create_repository", "Create a new GitHub repository.",
         {"name": ("string", "Repository name"), "description": ("string", "Description"),
          "private": ("boolean", "Whether the repo is private")}, ["name"]),
    tool("fork_repository", "Fork a repository to your account or organisation.",
         {"owner": ("string", "Repository owner"), "repo": ("string", "Repository name")},
         ["owner", "repo"]),
    tool("create_branch", "Create a branch from an existing ref.",
         {"owner": ("string", "Repository owner"), "repo": ("string", "Repository name"),
          "branch": ("string", "New branch"), "from_branch": ("string", "Source branch")},
         ["owner", "repo", "branch"]),
    tool("list_commits", "List commits on a branch.",
         {"owner": ("string", "Repository owner"), "repo": ("string", "Repository name"),
          "sha": ("string", "Branch or commit"), "per_page": ("integer", "Results per page")},
         ["owner", "repo"]),
    tool("list_issues", "List issues in a repository.",
         {"owner": ("string", "Repository owner"), "repo": ("string", "Repository name"),
          "state": ("string", "open, closed or all"), "per_page": ("integer", "Results per page")},
         ["owner", "repo"]),
    tool("get_issue", "Get one issue by number.",
         {"owner": ("string", "Repository owner"), "repo": ("string", "Repository name"),
          "issue_number": ("integer", "Issue number")}, ["owner", "repo", "issue_number"]),
    tool("create_issue", "Create an issue in a repository.",
         {"owner": ("string", "Repository owner"), "repo": ("string", "Repository name"),
          "title": ("string", "Issue title"), "body": ("string", "Issue body"),
          "labels": ("array", "Labels to apply")}, ["owner", "repo", "title"]),
    tool("update_issue", "Update an existing issue.",
         {"owner": ("string", "Repository owner"), "repo": ("string", "Repository name"),
          "issue_number": ("integer", "Issue number"), "title": ("string", "New title"),
          "state": ("string", "open or closed")}, ["owner", "repo", "issue_number"]),
    tool("add_issue_comment", "Comment on an issue or pull request.",
         {"owner": ("string", "Repository owner"), "repo": ("string", "Repository name"),
          "issue_number": ("integer", "Issue number"), "body": ("string", "Comment body")},
         ["owner", "repo", "issue_number", "body"]),
    tool("list_pull_requests", "List pull requests in a repository.",
         {"owner": ("string", "Repository owner"), "repo": ("string", "Repository name"),
          "state": ("string", "open, closed or all"), "per_page": ("integer", "Results per page")},
         ["owner", "repo"]),
    tool("get_pull_request", "Get one pull request by number.",
         {"owner": ("string", "Repository owner"), "repo": ("string", "Repository name"),
          "pull_number": ("integer", "Pull request number")}, ["owner", "repo", "pull_number"]),
    tool("create_pull_request", "Open a pull request.",
         {"owner": ("string", "Repository owner"), "repo": ("string", "Repository name"),
          "title": ("string", "PR title"), "body": ("string", "PR body"),
          "head": ("string", "Source branch"), "base": ("string", "Target branch")},
         ["owner", "repo", "title", "head", "base"]),
    tool("merge_pull_request", "Merge a pull request.",
         {"owner": ("string", "Repository owner"), "repo": ("string", "Repository name"),
          "pull_number": ("integer", "Pull request number"),
          "merge_method": ("string", "merge, squash or rebase")},
         ["owner", "repo", "pull_number"]),
]

POSTGRES = [
    tool("query", "Run a read only SQL query against the database.",
         {"sql": ("string", "SQL query to run")}, ["sql"]),
    tool("list_tables", "List tables in the database with row estimates.",
         {"schema": ("string", "Schema name")}, []),
    tool("describe_table", "Describe columns, types and constraints of a table.",
         {"table": ("string", "Table name"), "schema": ("string", "Schema name")}, ["table"]),
]

BRAVE = [
    tool("brave_web_search", "Search the web and return titles, URLs and snippets.",
         {"query": ("string", "Search query"), "count": ("integer", "Number of results"),
          "offset": ("integer", "Result offset")}, ["query"]),
    tool("brave_local_search", "Search for local businesses and places.",
         {"query": ("string", "Local search query"), "count": ("integer", "Number of results")},
         ["query"]),
]

MEMORY = [
    tool("create_entities", "Create entities in the knowledge graph.",
         {"entities": ("array", "Entities to create")}, ["entities"]),
    tool("create_relations", "Create relations between entities.",
         {"relations": ("array", "Relations to create")}, ["relations"]),
    tool("add_observations", "Add observations to existing entities.",
         {"observations": ("array", "Observations to add")}, ["observations"]),
    tool("delete_entities", "Delete entities and their relations.",
         {"entity_names": ("array", "Entity names to delete")}, ["entity_names"]),
    tool("search_nodes", "Search the knowledge graph by query.",
         {"query": ("string", "Search query")}, ["query"]),
    tool("open_nodes", "Open specific nodes by name.",
         {"names": ("array", "Node names to open")}, ["names"]),
    tool("read_graph", "Read the whole knowledge graph.", {}, []),
]


def main() -> None:
    stack = {
        "mcpServers": {
            "filesystem": {"command": "npx",
                           "args": ["-y", "@modelcontextprotocol/server-filesystem", "/home/user"],
                           "tools": FILESYSTEM},
            "github": {"command": "docker",
                       "args": ["run", "ghcr.io/github/github-mcp-server"],
                       "env": {"GITHUB_TOKEN": "redacted"},
                       "tools": GITHUB},
            "postgres": {"command": "npx",
                         "args": ["-y", "@modelcontextprotocol/server-postgres"],
                         "tools": POSTGRES},
            "brave-search": {"command": "npx",
                             "args": ["-y", "@modelcontextprotocol/server-brave-search"],
                             "env": {"BRAVE_API_KEY": "redacted"},
                             "tools": BRAVE},
            "memory": {"command": "npx",
                       "args": ["-y", "@modelcontextprotocol/server-memory"],
                       "tools": MEMORY},
        }
    }
    (HERE / "realistic-stack.json").write_text(json.dumps(stack, indent=2) + "\n")
    remote = {
        "mcpServers": {
            "remote-docs": {"type": "http", "url": "https://example.com/mcp",
                            "headers": {"Authorization": "Bearer redacted"}},
            "legacy-events": {"type": "sse", "url": "https://example.com/sse"},
            "local-files": {"command": "npx", "args": ["-y", "server-filesystem", "."],
                            "tools": FILESYSTEM[:3]},
        }
    }
    (HERE / "remote-servers.json").write_text(json.dumps(remote, indent=2) + "\n")
    total = sum(len(s["tools"]) for s in stack["mcpServers"].values())
    print(f"wrote realistic-stack.json ({total} tools) and remote-servers.json")


if __name__ == "__main__":
    main()
