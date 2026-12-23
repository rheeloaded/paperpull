const fs = require('node:fs');
const fake = JSON.parse(process.env.PAPERPULL_TEST_CDP);
function stall(stage) {
  if (fake.stall === stage) {
    fs.writeFileSync(fake.reached, '');
    Atomics.wait(new Int32Array(new SharedArrayBuffer(4)), 0, 0, 4000);
  }
}
const exit = process.exit;
process.exit = code => { stall('shutdown'); exit(code); };

class BrowserSocket extends EventTarget {
  constructor(endpoint) {
    super();
    stall('connect');
    if (endpoint !== fake.endpoint) throw new Error('Wrong socket');
    queueMicrotask(() => this.dispatchEvent(new Event(fake.reset ? 'error' : 'open')));
  }

  async send(data) {
    const {id, method, params, sessionId} = JSON.parse(data);
    fs.appendFileSync(fake.transcript, method + '\n');
    let result;
    switch (method) {
      case 'Target.getBrowserContexts':
        result = {browserContextIds: []};
        break;
      case 'Target.getTargets':
        result = {targetInfos: [...(fake.otherTabs || []), {type: 'page', targetId: 'tab', ...fake.tab}]};
        break;
      case 'Target.getTargetInfo':
        if (params.targetId !== 'tab') throw new Error('Wrong tab');
        result = {targetInfo: fake.after || fake.tab};
        break;
      case 'Target.attachToTarget':
        if (params.targetId !== 'tab' || !params.flatten) throw new Error('Wrong tab');
        result = {sessionId: 'tab-session'};
        break;
      case 'Page.getFrameTree':
        result = {frameTree: {frame: {id: 'frame'}}};
        break;
      case 'Page.createIsolatedWorld':
        if (params.frameId !== 'frame') throw new Error('Wrong frame');
        result = {executionContextId: 1};
        break;
      case 'Runtime.evaluate':
        stall('count');
        if (sessionId !== 'tab-session' || params.contextId !== 1 || !params.awaitPromise)
          throw new Error('Wrong evaluation context');
        if (fake.error) {
          this.dispatchEvent(new MessageEvent('message', {data: JSON.stringify({
            id, error: {message: fake.error},
          })}));
          return;
        }
        if (fake.native) return;
        global.location = {href: fake.url || fake.tab.url};
        const row = {getBoundingClientRect: () => ({width: 10, height: fake.hidden ? 0 : 10})};
        const dialog = {
          closest: selector => {
            if (selector !== fake.selector) throw new Error('Wrong dialog row selector');
            return {querySelectorAll: selector => {
              if (selector !== fake.menu) throw new Error('Wrong dialog menu selector');
              return [];
            }};
          },
          getAttribute: name => name === 'role' ? 'dialog' : 'blocking',
          tagName: 'DIV',
          offsetWidth: 1,
        };
        global.document = {
          title: fake.title ?? fake.tab.title,
          querySelectorAll: selector => {
            if (selector !== fake.selector) throw new Error('Wrong row selector');
            return fake.empty ? [] : [row];
          },
          body: {querySelectorAll: () => fake.covered ? [dialog] : []},
        };
        global.getComputedStyle = () => ({visibility: 'visible'});
        result = {result: {value: await eval(params.expression)}};
        break;
      default:
        throw new Error('Unexpected CDP command ' + method);
    }
    this.dispatchEvent(new MessageEvent('message', {data: JSON.stringify({id, result})}));
  }
}
global.WebSocket = BrowserSocket;
