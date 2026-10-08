import { describe, expect, it } from 'vitest'
import { bindWater, segmentLabel, waterItem, waterPreview, waterState } from './meterWater'

describe('meterWater 分段', () => {
  it('月中换租：前一段止于下一段起始前一天，后一段从起始日起', () => {
    const first = { room_id: 1, segment_start: '2026-09-01' }
    const second = { room_id: 1, segment_start: '2026-09-16' }
    const rows = [first, second]
    expect(segmentLabel(rows, first)).toBe('至 9/15')
    expect(segmentLabel(rows, second)).toBe('9/16 起')
    expect(segmentLabel([{ room_id: 2, segment_start: '2026-09-01' }], { room_id: 2, segment_start: '2026-09-01' })).toBe('')
  })
})

describe('meterWater 水费格', () => {
  const fresh = (extra = {}) => ({ charge_id: null, default_adults: 2, default_children: 1, default_adult_price: 15, default_child_price: 5, ...extra })

  it('无记录按合同人数预填，预填未改动是 prefill，改了是 dirty', () => {
    const cell = fresh()
    bindWater(cell)
    expect(waterState(cell)).toBe('prefill')
    expect(Number(waterPreview(cell))).toBe(35)
    cell.editAdults = 3
    expect(waterState(cell)).toBe('dirty')
  })

  it('本段不满一个月：按金额、留空，不按整月人数预填（C-10）', () => {
    const cell = fresh({ partial_month: true })
    bindWater(cell)
    expect(cell.editMode).toBe('amount')
    expect(waterState(cell)).toBe('empty')
  })

  it('按金额提交校验上限与两位小数', () => {
    const cell = fresh()
    bindWater(cell)
    cell.editMode = 'amount'
    cell.editAmount = 1.234
    expect(waterItem({ lease_id: 7, water: cell }, 1000).error).toContain('两位小数')
    cell.editAmount = 2000
    expect(waterItem({ lease_id: 7, water: cell }, 1000).error).toContain('0 到 1000')
    cell.editAmount = 12.5
    expect(waterItem({ lease_id: 7, water: cell }, 1000).item).toEqual({ lease_id: 7, amount: 12.5 })
  })
})
