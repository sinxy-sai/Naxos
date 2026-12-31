# Naxos for VS Code

Install the Naxos CLI and put it on PATH or set naxos.executable. Run npm ci in this
folder and launch Code with this folder as its extension development path. Open
a trusted folder with .nax files. Choose Debug Naxos in Run and Debug to launch
the current file. The extension starts naxos lsp and naxos dap over stdio.

Debugging uses the unoptimized VM with empty stdin. It supports file and line
breakpoints, pause, continue, step in/out/over, stack frames and local previews.
Foreign libraries cannot be loaded by this adapter.
