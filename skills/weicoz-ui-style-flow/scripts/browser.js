// Executed by test_browser.py only on the in-memory, isolated example.
async page => {
  const html = __EXAMPLE__
  const results = []
  const check = (ok, code) => { if (!ok) throw Error(code) }
  const rect = selector => page.locator(selector).boundingBox()
  const stable = async () => Promise.all(['#name', '#count', '#plus', '.row', '#legend'].map(rect))
  const wait = () => page.waitForTimeout(360)

  async function controls() {
    const start = await stable()
    const icon = await rect('#plus span'), button = await rect('#plus')
    // Calibrated only to this row, not a universal size limit.
    check(icon.width <= start[0].height * 1.25 && icon.height <= start[0].height * 1.25, 'visual')
    check(button.width >= 44 && button.height >= 44, 'target')
    const count = page.locator('#count')
    for (const [id, delta] of [['#plus',1],['#minus',-1]]) {
      const box = await rect(id)
      for (const [x,y] of [[22,22],[2,2],[42,2],[2,42],[42,42]]) {
        const old = Number(await count.inputValue())
        await page.mouse.click(box.x+x, box.y+y)
        check(Number(await count.inputValue()) === old + delta, 'collision')
      }
    }
    for (const n of ['9','10','123456']) {
      await count.fill(n)
      check(await count.evaluate(el => el === document.activeElement && el.scrollWidth <= el.clientWidth)
        && await count.inputValue() === n, 'edit')
      for (const selected of [true,false]) {
        await page.click('#mark')
        check(await page.getAttribute('#mark','aria-pressed') === String(selected), 'selection')
        check(JSON.stringify(start) === JSON.stringify(await stable()), 'shift')
      }
    }
    await page.focus('#plus')
    await page.keyboard.press('Enter')
    check(await count.inputValue() === '123457', 'keyboard')
    return {icon:icon.width, target:button.width, row:start[3].height}
  }

  async function diagram(reduced) {
    await page.emulateMedia({reducedMotion:reduced ? 'reduce' : 'no-preference'})
    const start = (await rect('#node')).x
    await page.click('#node')
    const mid = await page.evaluate(async () => {
      const node = document.querySelector('#node')
      const values = []
      const end = performance.now()+330
      do {
        await new Promise(resolve => requestAnimationFrame(resolve))
        values.push(node.getBoundingClientRect().x)
      } while (performance.now()<end)
      return values
    })
    const final = (await rect('#node')).x
    check(final > start+100 && await page.textContent('#label') === '已排'
      && await page.textContent('#status') === '已排'
      && await page.getAttribute('#legend','aria-pressed') === 'true', 'inside-svg')
    const frames = mid.filter(v => v>start+1 && v<final-1).length
    check(reduced ? !frames && mid.every(x => Math.abs(final-x)<1) : frames>0,
          reduced ? 'reduce' : 'static-svg')
    await page.focus('#legend')
    await page.keyboard.press('Space')
    await wait()
    check(Math.abs((await rect('#node')).x-start)<1 && await page.textContent('#label') === '待排', 'svg-reset')
    return {frames, start, final}
  }

  async function reverse() {
    const trajectory = await page.evaluate(async () => {
      const toggle = document.querySelector('#toggle'), drawer = document.querySelector('#drawer')
      const read = () => [drawer.getBoundingClientRect().x, Number(getComputedStyle(drawer).opacity)]
      const frame = () => new Promise(resolve => requestAnimationFrame(resolve))
      const runs = []
      for (const delay of [84,196]) {
        const closed = read()
        toggle.click()
        const until = performance.now()+delay, frames = []
        do { await frame(); frames.push(read()) } while (performance.now()<until)
        const at = read()
        toggle.click()
        const after = read()
        await frame()
        const next = read()
        await new Promise(resolve => setTimeout(resolve,360))
        runs.push({closed, at, after, next, end:read(), frames})
      }
      return runs
    })
    for (const {closed, at, after, next, end} of trajectory) {
      check(at[1]>0 && at[1]<1 && Math.abs(at[0]-after[0])<1 &&
        next[0]>=at[0]-1 && end[1]===0 && end[0]===closed[0], 'reverse')
    }
    await page.click('#toggle')
    await wait()
    await page.click('#toggle')
    await page.waitForTimeout(80)
    await page.click('#toggle')
    await wait()
    check(await page.locator('#drawer').evaluate(el => !el.inert && getComputedStyle(el).opacity==='1'), 'reopen')
    await page.keyboard.press('Escape')
    await wait()
    check(await page.evaluate(() => document.activeElement.id==='toggle' && document.querySelector('#drawer').inert), 'focus')
    return trajectory
  }

  const faults = {
    visual:'#plus span {transform:scale(1.75)}',
    target:'#plus {height:32px;min-height:32px}',
    collision:'#minus::after {content:""; position:absolute; inset:0 -90px 0 0; z-index:2}',
    shift:'#mark[aria-pressed=true] {width:52px}',
    edit:'#count {width:32px}',
    'inside-svg':'#legend[aria-pressed=true] #node {transform:none}',
    'static-svg':'#node {transition:none}',
    reduce:'#node {transition:transform 280ms ease-out}',
    reverse:'#drawer:not(.show) {transition:none}'
  }
  for (const [width,height] of [[375,812],[390,844]]) {
    await page.setViewportSize({width,height})
    for (const [fault,css] of [['', ''], ...Object.entries(faults)]) {
      await page.goto('about:blank')
      await page.emulateMedia({reducedMotion:'no-preference'})
      await page.setContent(html)
      if (css) await page.addStyleTag({content:css})
      const row = {width, fault}
      try {
        if (!fault || ['visual','target','collision','shift','edit'].includes(fault)) row.controls = await controls()
        if (!fault || fault==='reverse') row.reverse = await reverse()
        if (!fault || fault.includes('svg')) row.normal = await diagram(false)
        if (!fault || fault==='reduce') row.reduced = await diagram(true)
        check(!fault, 'missed-' + fault)
      } catch (error) {
        if (!fault || error.message!==fault) throw error
        row.caught = error.message
      }
      results.push(row)
    }
  }
  return results
}
