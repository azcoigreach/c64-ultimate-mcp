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
});
