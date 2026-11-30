import { slimCss, slimStyleTags } from '../../scripts/slim-css.mjs';

describe('slimCss (pre-rendered critical CSS)', () => {
  it('drops legacy flex/transform prefixes but keeps the standard declarations', () => {
    const css = '.a{display:-webkit-box;display:-webkit-flex;display:-ms-flexbox;display:flex;-webkit-box-flex:0;-webkit-flex-grow:0;-ms-flex-positive:0;flex-grow:0;-webkit-transform:none;-moz-transform:none;-ms-transform:none;transform:none;}';
    expect(slimCss(css)).toBe('.a{display:flex;flex-grow:0;transform:none}');
  });

  it('keeps prefixes Safari still needs', () => {
    const css = '.b{-webkit-user-select:none;-moz-user-select:none;-ms-user-select:none;user-select:none;-webkit-backdrop-filter:blur(2px);backdrop-filter:blur(2px);position:-webkit-sticky;position:sticky}';
    expect(slimCss(css)).toBe('.b{-webkit-user-select:none;user-select:none;-webkit-backdrop-filter:blur(2px);backdrop-filter:blur(2px);position:-webkit-sticky;position:sticky}');
  });

  it('unwraps always-true min-width:0px queries and keeps real ones', () => {
    const css = '.c{color:red}@media (min-width:0px){.c{margin:0}}@media (min-width:900px){.c{-webkit-flex-direction:row;flex-direction:row}}';
    expect(slimCss(css)).toBe('.c{color:red}.c{margin:0}@media (min-width:900px){.c{flex-direction:row}}');
  });

  it('leaves keyframes, selectors with prefixes and data URIs intact', () => {
    const css = '@keyframes k{from{opacity:0}to{opacity:1}}.d::-moz-focus-inner{border-style:none}.e{background:url("data:image/svg+xml;utf8,<svg/>")}';
    expect(slimCss(css)).toBe(css);
  });

  it('only rewrites the text inside <style> tags', () => {
    const html = '<style data-emotion="css a">.a{-ms-flex-positive:0;flex-grow:0}</style><div style="x">-ms-flex-positive:0;</div>';
    expect(slimStyleTags(html)).toBe('<style data-emotion="css a">.a{flex-grow:0}</style><div style="x">-ms-flex-positive:0;</div>');
  });
});
