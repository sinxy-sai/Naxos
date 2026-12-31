const vscode = require('vscode')
const { LanguageClient } = require('vscode-languageclient/node')
let client

function executable() {
  return vscode.workspace.getConfiguration('naxos').get('executable', 'naxos')
}

async function activate(context) {
  context.subscriptions.push(vscode.debug.registerDebugAdapterDescriptorFactory('naxos', {
    createDebugAdapterDescriptor() {
      return new vscode.DebugAdapterExecutable(executable(), ['dap'])
    }
  }))
  client = new LanguageClient('naxos', 'Naxos',
    { command: executable(), args: ['lsp'] },
    { documentSelector: [{ scheme: 'file', language: 'naxos' }] })
  await client.start()
}

module.exports = { activate, deactivate: () => client?.stop() }
