# Open the local dashboard

From a trusted checkout on a Mac with Python 3 available, double-click **Open Agent HQ.command** in Finder. A Terminal window keeps the local server running. You do not need to type a command. If macOS blocks an unverified download, leave its security settings in place. This development launcher is unsigned.

In the browser, open **Projects**, choose the root of one local Git repository and add a task. Adding a project does not start a paid model or grant permission to execute commands.

Return to the same address to see your work. To stop the server press Control-C in its Terminal window. Your database stays at `~/.agent-hq/agent-hq.db` unless you selected a different database. Back it up before switching versions.

On a system with Python 3 and Git, developers can run `python3 bin/agent-hq ui`. If another service occupies port 7788, choose a free port with `python3 bin/agent-hq ui --port 7790`. Use a separate port for each database. The health endpoint identifies a running dashboard without returning project data. It does not authenticate a workspace.
