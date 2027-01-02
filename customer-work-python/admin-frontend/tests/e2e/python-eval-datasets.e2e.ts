import { spawn } from 'node:child_process'
import { mkdtemp, rm } from 'node:fs/promises'
import { createServer } from 'node:net'
import { tmpdir } from 'node:os'
import { basename, dirname, join, resolve } from 'node:path'
import { expect, test, type BrowserContext } from '@playwright/test'

test('原评测中心通过真实 Python 完成用例、冻结版本、差异与跨管理员审核', async ({ browser,baseURL }) => {
  test.setTimeout(150_000)
  const temporary=await mkdtemp(join(tmpdir(),'cw-eval-e2e-'))
  const project=resolve(process.cwd(),'..')
  const socket=createServer()
  await new Promise<void>((done,reject)=>socket.once('error',reject).listen(0,'127.0.0.1',done))
  const address=socket.address()
  if (!address || typeof address==='string') throw new Error('未能分配端口')
  await new Promise<void>(done=>socket.close(()=>done()))
  const origin=`http://127.0.0.1:${address.port}`
  const backend=spawn(join(project,'.venv',process.platform==='win32'?'Scripts/python.exe':'bin/python'),
    [join(process.cwd(),'tests/e2e/python_eval_fixture.py')],{cwd:project,
      env:{...process.env,TEST_EVAL_DB:join(temporary,'test.db'),TEST_EVAL_PORT:String(address.port)},stdio:'ignore'})
  const contexts:BrowserContext[]=[]
  const forbidden:string[]=[]
  try {
    await expect.poll(async()=>{
      if (backend.exitCode!==null) throw new Error('隔离评测后端提前退出')
      try { return (await fetch(origin+'/health')).status } catch { return 0 }
    },{timeout:30_000}).toBe(200)
    async function actor(identity:string) {
      const session=await (await fetch(origin+'/__test/session/'+identity)).json()
      const context=await browser.newContext({baseURL}); contexts.push(context)
      await context.addInitScript(({token,identity})=>{
        if (!['http:','https:'].includes(location.protocol)) return
        localStorage.setItem('admin-token',token); localStorage.setItem('admin-username',identity)
        localStorage.setItem('admin-nickname',identity); localStorage.setItem('admin-approval-status','APPROVED')
      },{token:session.token,identity})
      await context.route(url=>url.pathname.startsWith('/api/'),async route=>{
        const url=new URL(route.request().url())
        if (/\/api\/eval\/(run|runs)(\/|$)/.test(url.pathname)) forbidden.push(url.pathname)
        const response=await route.fetch({url:origin+url.pathname+url.search})
        await route.fulfill({response})
      })
      const page=await context.newPage(); page.setDefaultTimeout(10_000); await page.goto('/ops/eval')
      await expect(page.getByText('当前可维护用例、创建版本、审核与比对；评测运行尚未开放。')).toBeVisible()
      await page.getByText('回复质量',{exact:true}).click()
      return page
    }
    const author=await actor('dataset-author')
    await author.getByRole('button',{name:'新增用例',exact:true}).click()
    const editor=author.getByRole('dialog',{name:'新增评测用例'})
    await editor.getByLabel('用例编号',{exact:true}).fill('browser-case')
    await editor.getByLabel('用户输入',{exact:true}).fill('如何办理退货？')
    await editor.getByLabel(/期望/).fill('旧版期望：先核对订单')
    await editor.getByRole('button',{name:'保存用例'}).click()
    await expect(editor).not.toBeVisible()
    async function release(name:string) {
      await author.getByRole('button',{name:'创建命名版本',exact:true}).click()
      const dialog=author.getByRole('dialog',{name:'创建数据集版本'})
      await dialog.getByLabel('版本名称').fill(name)
      await dialog.getByRole('button',{name:'确定',exact:true}).click()
      await expect(dialog).not.toBeVisible()
    }
    await release('browser-v1')
    const row=author.locator('.el-table__body tr:visible').filter({hasText:'browser-case'})
    await row.getByRole('button',{name:'编辑',exact:true}).click()
    await author.getByRole('dialog',{name:'编辑评测用例'}).getByLabel(/期望/).fill('新版期望：核对订单与退货原因')
    await author.getByRole('dialog',{name:'编辑评测用例'}).getByRole('button',{name:'保存用例'}).click()
    await expect(author.getByRole('dialog',{name:'编辑评测用例'})).not.toBeVisible()
    await release('browser-v2')
    await author.getByRole('tab',{name:'命名版本与审核'}).click()
    const latest=author.locator('.el-table__body tr:visible').filter({hasText:'browser-v2'})
    await latest.getByRole('button',{name:'与前版 diff'}).click()
    const diff=author.getByRole('dialog',{name:'数据集版本差异'})
    await expect(diff).toContainText('browser-case'); await expect(diff).toContainText('旧版期望'); await expect(diff).toContainText('新版期望')
    await diff.getByRole('button',{name:/close|关闭/i}).first().click()
    const reviewer=await actor('dataset-reviewer')
    await reviewer.getByRole('tab',{name:'命名版本与审核'}).click()
    const pending=reviewer.locator('.el-table__body tr:visible').filter({hasText:'browser-v2'})
    await pending.getByRole('button',{name:'通过',exact:true}).click()
    const review=reviewer.getByRole('dialog',{name:'通过版本'})
    await review.getByLabel('审核意见（可选）').fill('独立核验通过')
    await review.getByRole('button',{name:'确定',exact:true}).click()
    await expect(review).not.toBeVisible(); await expect(pending).toContainText('APPROVED')
    expect(forbidden).toEqual([])
  } finally {
    for (const context of contexts) await context.close().catch(()=>{})
    await fetch(origin+'/__test/shutdown',{method:'POST',signal:AbortSignal.timeout(3000)}).catch(()=>{})
    await new Promise<void>(done=>{
      if (backend.exitCode!==null) return done()
      backend.once('exit',()=>done()); setTimeout(done,5000)
    })
    if (backend.exitCode===null) backend.kill()
    if (dirname(resolve(temporary))!==resolve(tmpdir()) || !basename(temporary).startsWith('cw-eval-e2e-')) throw new Error('测试目录越界')
    await rm(temporary,{recursive:true,force:true}).catch(()=>{})
  }
})
