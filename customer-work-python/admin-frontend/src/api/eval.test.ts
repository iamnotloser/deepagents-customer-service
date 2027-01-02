import { beforeEach,expect,it,vi } from 'vitest'
import { request } from './request'
import { updateDatasetCase,deleteDatasetCase } from './eval'

vi.mock('./request',()=>({request:vi.fn()}))
beforeEach(()=>vi.mocked(request).mockClear())

it('使用服务器返回的版本核对编辑，版本不混入原 Java 请求体',()=>{
  updateDatasetCase('QUALITY','a/b',{caseId:'a/b',input:'问题',expected:'要点',revision:0})
  expect(request).toHaveBeenCalledWith({url:'/eval/datasets/QUALITY/cases/a%2Fb',method:'put',
    data:{caseId:'a/b',input:'问题',expected:'要点'},headers:{'X-Eval-Revision':'0'}})
})
it('没有版本元数据时保持原 Java 请求语义',()=>{
  updateDatasetCase('INTENT','seed',{caseId:'seed',input:'问题'})
  expect(request).toHaveBeenCalledWith({url:'/eval/datasets/INTENT/cases/seed',method:'put',data:{caseId:'seed',input:'问题'},headers:undefined})
})
it('删除沿用当前行版本，避免旧确认删除新覆盖',()=>{
  deleteDatasetCase('QUALITY','case',7)
  expect(request).toHaveBeenCalledWith({url:'/eval/datasets/QUALITY/cases/case',method:'delete',headers:{'X-Eval-Revision':'7'}})
})
