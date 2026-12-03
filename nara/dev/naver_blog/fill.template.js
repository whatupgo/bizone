async page => {
  // 네이버 블로그 글쓰기 화면에 제목·본문(서식 붙여넣기)·태그·카테고리를 채우고 '발행 설정' 창을 열어 둠.
  // 최종 '발행' 버튼은 누르지 않음 (사람이 확인 후 누름). post.ps1 이 글 JSON 을 넣어 실행.
  const POST = __POST__;
  const CATEGORY = __CATEGORY__;
  const SAVE = __SAVE__;
  const out = [];
  await page.context().grantPermissions(['clipboard-read', 'clipboard-write'], { origin: 'https://blog.naver.com' });
  // post.ps1 이 먼저 새 글쓰기 화면으로 이동시켜 둠 (쓰던 화면이면 '나가기' 확인창 수락)
  if (!page.frame({ name: 'mainFrame' })) { await page.goto('https://blog.naver.com/GoBlogWrite.naver'); await page.waitForTimeout(1500); }
  if (/nid\.naver\.com/.test(page.url())) return 'LOGIN_REQUIRED';
  await page.waitForSelector('#mainFrame', { timeout: 20000 });
  const fr = page.frame({ name: 'mainFrame' });
  const f = page.frameLocator('#mainFrame');
  await f.locator('.se-documentTitle .se-text-paragraph').first().waitFor({ timeout: 20000 });
  await page.waitForTimeout(1500);
  // '작성 중인 글이 있습니다' → 취소(새 글), 도움말 닫기
  for (const sel of ['.se-popup-button-cancel', '.se-help-panel-close-button']) {
    const el = f.locator(sel).first();
    if (await el.isVisible().catch(() => false)) { await el.click(); out.push('closed ' + sel); await page.waitForTimeout(600); }
  }
  const title = await fr.evaluate(() => (document.querySelector('.se-documentTitle')?.innerText || '').trim());
  if (title && title !== '제목') return 'EDITOR_NOT_EMPTY: ' + title.slice(0, 60);

  await f.locator('.se-documentTitle .se-text-paragraph').first().click();
  await page.keyboard.type(POST.title, { delay: 10 });
  out.push('제목');

  await f.locator('.se-component.se-text .se-text-paragraph').first().click();
  await fr.evaluate(async ({ html, text }) => {
    await navigator.clipboard.write([new ClipboardItem({ 'text/html': new Blob([html], { type: 'text/html' }),
                                                         'text/plain': new Blob([text], { type: 'text/plain' }) })]);
  }, POST);
  await page.keyboard.press('Control+V');
  await page.waitForTimeout(3000);
  const tables = await fr.evaluate(() => document.querySelectorAll('.se-component.se-table').length);
  out.push('본문(표 ' + tables + '개)');

  // 발행 설정 창 열기 → 태그·카테고리 (최종 발행 버튼은 안 누름)
  await f.locator('button[class*="publish_btn"]').first().click();
  await page.waitForTimeout(1500);
  const tagInput = f.locator('[class*="layer_publish"] input[class*="tag_input"]').first();
  for (const t of POST.tags.slice(0, 30)) {
    await tagInput.click();
    await page.keyboard.type(String(t).replace(/[#\s,]/g, ''), { delay: 15 });
    await page.keyboard.press('Enter');
    await page.waitForTimeout(250);
  }
  out.push('태그 ' + POST.tags.length + '개');
  if (CATEGORY) {
    await f.locator('[class*="layer_publish"] button[class*="selectbox_button"]').first().click();
    await page.waitForTimeout(800);
    const labels = f.locator('[class*="layer_publish"] label[class*="radio_label"]');
    const n = await labels.count();
    let hit = false;
    for (let i = 0; i < n; i++) {
      const t = (await labels.nth(i).innerText()).split('\n').pop().trim();
      if (t === CATEGORY) { await labels.nth(i).click(); hit = true; break; }
    }
    if (!hit) await f.locator('[class*="layer_publish"] button[class*="selectbox_button"]').first().click();
    out.push(hit ? '카테고리 ' + CATEGORY : '카테고리 없음(' + CATEGORY + ')');
  }
  if (SAVE) {   // 발행 설정 창 닫고 임시저장 (발행 아님 — 나만 보는 임시저장 글)
    const fold = f.locator('[class*="layer_publish"] button[class*="publish_fold"]').first();
    if (await fold.isVisible().catch(() => false)) { await fold.click(); await page.waitForTimeout(600); }
    const cnt = async () => parseInt((await f.locator('button[class*="save_count_btn"]').first().innerText().catch(() => '0')).replace(/\D/g, '') || '0', 10);
    const before = await cnt();
    await f.locator('button[class*="save_btn"]').first().click();
    let after = before;
    for (let i = 0; i < 20 && after <= before; i++) { await page.waitForTimeout(500); after = await cnt(); }
    out.push(after > before ? '임시저장(' + after + ')' : '임시저장 확인 못 함');
  }
  return 'OK ' + out.join(' / ');
}
