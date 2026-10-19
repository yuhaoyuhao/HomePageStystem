import { describe, expect, it } from 'vitest'
import { currentStep, monthlySteps } from './monthlyTasks'

const row = (over = {}) => ({ lease_id: 1, room_no: '101', missing: [], locked: false, bill: null, ...over })
const bill = (remaining, over = {}) => ({ id: 9, status: remaining ? 'unpaid' : 'paid', amount_due: 1000, amount_received: 1000 - remaining, remaining, ...over })

describe('monthlySteps 本月三步', () => {
  it('没抄表的户排在第 1 步，当前步骤是抄表', () => {
    const steps = monthlySteps([row({ missing: ['electric', 'water'] }), row({ lease_id: 2 })])
    expect(steps.map((step) => step.state)).toEqual(['todo', 'todo', 'empty'])
    expect(steps[0].status).toBe('还差 1 户没录（共 2 户）')
    expect(steps[2].status).toBe('先出账单，才能收房租')
    expect(currentStep(steps).key).toBe('meter')
  })

  it('已收齐的户读数锁定：不算还差，单独说明', () => {
    const steps = monthlySteps([row({ missing: ['electric'], locked: true, bill: bill(0) })])
    expect(steps[0].state).toBe('done')
    expect(steps[0].hints).toEqual(['另有 1 户已经收齐房租，这个月不能再录了。'])
  })

  it('出账前没抄表时提示可以先出账', () => {
    const steps = monthlySteps([row({ missing: ['water'] })])
    expect(steps[1].hints[0]).toContain('现在出账也可以')
  })

  it('收房租按分累计还差的钱，没抄表的户给出提醒', () => {
    const steps = monthlySteps([
      row({ bill: bill(0.1) }),
      row({ lease_id: 2, missing: ['electric'], bill: bill(0.2, { id: 10 }) }),
      row({ lease_id: 3, bill: bill(0, { id: 11 }) }),
    ])
    const rent = steps[2]
    expect(rent.status).toBe('还差 2 户没收齐，共 ¥0.30')
    expect(rent.done).toBe(1)
    expect(rent.hints[0]).toContain('先抄表再收齐')
  })

  it('三步都做完时没有当前步骤', () => {
    const steps = monthlySteps([row({ bill: bill(0) })])
    expect(steps.every((step) => step.state === 'done')).toBe(true)
    expect(currentStep(steps)).toBeUndefined()
  })

  it('没有在租房间时没有当前步骤', () => {
    expect(currentStep(monthlySteps([]))).toBeUndefined()
  })
})
