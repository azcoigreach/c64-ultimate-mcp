// Native browser integration, served from the checkout by Web Test Runner.
describe('offline REU inspector', function () {
  this.timeout(10000);
  let frame;
  const element = id => frame.contentDocument.getElementById(id);
  function check(value, message) {
    if (!value) throw Error(message);
  }
  beforeEach(async () => {
    frame = document.createElement('iframe');
    frame.width = '1280';
    frame.height = '900';
    frame.src = '/inspector/index.html';
    await new Promise(resolve => {
      frame.onload = resolve;
      document.body.append(frame);
    });
    check(element('addr').value === '00FFFE', 'Sample did not load');
  });
  afterEach(() => frame.remove());

  it('fits a phone and desktop and follows bank focus', () => {
    element('b0').focus();
    element('b0').dispatchEvent(new KeyboardEvent('keydown', {key: 'ArrowRight'}));
    check(frame.contentDocument.activeElement === element('b1'), 'Bank lost focus');
    check(element('addr').value === '010000', 'Wrong bank address');
    for (const width of [1280, 375]) {
      frame.width = String(width);
      const doc = frame.contentDocument.documentElement;
      check(doc.scrollWidth <= doc.clientWidth, 'Page overflows at ' + width + 'px');
    }
  });

  it('renders two distinct antenna frames on a real canvas', () => {
    element('showRegions').click();
    element('regionJump').value = '1';
    element('visitRegion').click();
    element('showPreview').click();
    const canvas = element('pixels');
    check(canvas.offsetWidth > 0 && !canvas.hidden, 'No visible preview');
    const first = canvas.toDataURL();
    element('nextFrame').click();
    check(element('addr').value === '030040', 'Wrong frame stride');
    check(canvas.toDataURL() !== first, 'Preview did not change');
  });

  it('reads a local file and searches across banks', async () => {
    const bytes = new Uint8Array(131072);
    bytes.set([65, 66, 65, 66, 65], 65534);
    const transfer = new DataTransfer();
    transfer.items.add(new File([bytes], 'crossing.reu'));
    const file = element('file');
    file.files = transfer.files;
    await file.onchange();
    check(element('filename').textContent.includes('crossing.reu'), 'File did not load');
    check(element('b2').disabled, 'Unavailable bank enabled');
    element('findType').value = 'text';
    element('pattern').value = 'ABA';
    element('find').click();
    check(element('addr').value === '00FFFE', 'Missing cross-bank match');
    element('nextHit').click();
    check(element('addr').value === '010000', 'Missing overlapping match');
  });

  it('persists a bank 01 bookmark and exports the exact selected bytes', async () => {
    check(element('pageCrc').textContent.endsWith('114BC870'), 'Bank 00 checksum');
    element('next').click();
    check(element('pageCrc').textContent.endsWith('8261D053'), 'Bank 01 checksum');
    element('showBookmarks').click();
    element('markName').value = 'First byte of bank 01';
    element('mark').click();
    await new Promise(resolve => {
      frame.onload = resolve;
      frame.contentWindow.location.reload();
    });
    element('showBookmarks').click();
    element('visit').click();
    check(element('addr').value === '010000', 'Bookmark was lost on reload');
    element('forget').click();

    // Capture the browser's download in this disposable iframe without writing a file.
    const win = frame.contentWindow;
    let output, filename;
    win.URL.createObjectURL = blob => { output = blob; return 'about:blank'; };
    win.HTMLAnchorElement.prototype.click = function () { filename = this.download; };
    element('showExport').click();
    element('start').value = '00FFFE';
    element('size').value = '3';
    element('export').click();
    check(filename === 'reu-00FFFE-3.bin', 'Unexpected download name');
    const bytes = new Uint8Array(await output.arrayBuffer());
    check(bytes.length === 3 && bytes[0] === 0xaf && bytes[1] === 0x49 && bytes[2] === 0xac,
          'Export does not match the sample across banks');
  });

  it('imports a trace and locates failed verification without issuing DMA', async () => {
    const transfer = new DataTransfer();
    const event = {source:'mcp', direction:'Compare', address:'00FFFE', c64:'C100',
      timestamp:'2026-12-30T00:00:00+00:00', duration_us:18502, length:4};
    const trace = {format:'DMT1', source:'mcp', dropped:3, saturated:false, events:[
      {...event, sequence:4, verification:'passed'},
      {...event, sequence:5, verification:'failed', mismatch:'010001'}
    ]};
    transfer.items.add(new File([JSON.stringify(trace)], 'failures.json'));
    // Observe attempted API calls even if the offline CSP would block them.
    const requests = [];
    frame.contentWindow.fetch = async input => {
      requests.push(String(input));
      return new Response(null, {status: 403});
    };
    element('showTrace').click();
    const file = element('traceFile');
    file.files = transfer.files;
    await file.onchange();
    check(requests.length === 0, 'Trace import requested ' + requests.join(', '));
    check(element('traceInfo').textContent.includes('3 dropped'), 'Missing loss indicator');
    element('nextFailure').click();
    check(element('addr').value === '010001', 'Did not locate the first mismatch');
    check(element('transfer').textContent.includes('failed'), 'Missing failure status');
    element('prevEvent').click();
    check(element('addr').value === '00FFFE', 'Previous event crossed the wrong bank');
    check(requests.length === 0, 'Trace replay requested ' + requests.join(', '));
    check(element('getTrace').hidden && element('showWatch').hidden, 'Offline reader visible');
  });

  it('finds a damaged PAK byte, named region and assembly line through native file inputs', async () => {
    async function select(id, name, data) {
      const transfer = new DataTransfer();
      transfer.items.add(new File([data instanceof Uint8Array ? data : JSON.stringify(data)], name));
      const input = element(id);
      input.files = transfer.files;
      await input.onchange();
    }
    const image = new Uint8Array(262144);
    image[0x1082a] = 0xba;
    await select('file', 'actual.reu', image);
    image[0x1082a] = 0xbb;
    await select('ref', 'expected.reu', image);
    check(element('diffs').textContent === '1 byte', 'Unexpected image differences');
    element('showRegions').click();
    const region = {address:'010800', length:4096, name:'Episode_1', state:'allocated'};
    await select('mapFile', 'regions.json', {capacity_bytes:image.length, regions:[region]});
    element('showTrace').click();
    await select('symbolFile', 'c64.json', {format:'LDS1', space:'c64', matches:[
      {address:'08EF', name:'chunk1', file:'station_loader.s', line:53}
    ]});
    await select('symbolFile', 'reu.json', {format:'LDS1', space:'reu', matches:[
      {address:region.address, name:region.name}
    ]});
    await select('traceFile', 'trace.json', {format:'DMT1', source:'fixture', dropped:0,
      saturated:false, events:[{sequence:2, source:'fixture', direction:'C64 → REU', c64:'199C',
        address:region.address, length:region.length, checkpoint:'08EF',
        verification:'failed', mismatch:'01082A'}]});
    element('nextFailure').click();
    check(element('addr').value === '01082A', 'Wrong mismatch address');
    check(element('regionStatus').textContent.includes(region.name), 'Missing named region');
    const info = element('symbolInfo').textContent;
    check(info.includes('chunk1') && info.includes('station_loader.s line 53') &&
          info.includes('REU $010800 Episode_1'), 'Missing source or REU label');
    check(element('traceInfo').textContent.includes('Synthetic fixture'), 'Missing replay label');
  });
});
