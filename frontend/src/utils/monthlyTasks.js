import { money } from './format'

/**
 * 「本月要做的事」三步的进度，页面与简洁首页共用一份。
 * 输入是 GET /dashboard/monthly-tasks 的 rows（一户一行），这里只数数、写白话，
 * 不判断「缺什么」「锁没锁」——那两条口径归后端 utility_billing。
 *
 * 每步：{ key, no, title, total, done, pending: rows, status, hints, state: 'done'|'todo'|'empty' }
 */
const stateOf = (total, pending) => (!total ? 'empty' : pending ? 'todo' : 'done')

export function monthlySteps(rows) {
  const all = rows || []
  // 已收齐房租的户读数锁定，补不了，不算「还差」，单独说明
  const meterPending = all.filter((row) => row.missing.length && !row.locked)
  const meterLocked = all.filter((row) => row.missing.length && row.locked)
  const billPending = all.filter((row) => !row.bill)
  const billed = all.filter((row) => row.bill)
  const rentPending = billed.filter((row) => row.bill.remaining > 0)
  const rentLeft = rentPending.reduce((sum, row) => sum + Math.round(row.bill.remaining * 100), 0) / 100
  const steps = [
    {
      key: 'meter', no: 1, title: '抄电表、录水费', total: all.length, done: all.length - meterPending.length, pending: meterPending,
      status: meterPending.length ? `还差 ${meterPending.length} 户没录（共 ${all.length} 户）` : `${all.length} 户都录完了`,
      hints: meterLocked.length ? [`另有 ${meterLocked.length} 户已经收齐房租，这个月不能再录了。`] : [],
    },
    {
      key: 'bill', no: 2, title: '出账单', total: all.length, done: billed.length, pending: billPending,
      status: billPending.length ? `还差 ${billPending.length} 户没出账（共 ${all.length} 户）` : `${all.length} 户的账单都出好了`,
      hints: billPending.length && meterPending.length ? [`还有 ${meterPending.length} 户没抄表。现在出账也可以，抄表以后电费和水费会自动加进账单。`] : [],
    },
    {
      key: 'rent', no: 3, title: '收房租', total: billed.length, done: billed.length - rentPending.length, pending: rentPending,
      status: !billed.length ? '先出账单，才能收房租' : rentPending.length ? `还差 ${rentPending.length} 户没收齐，共 ${money(rentLeft)}` : `${billed.length} 户都收齐了`,
      hints: rentPending.some((row) => row.missing.length && !row.locked) ? ['标着「还没抄表」的户，先抄表再收齐。收齐以后，这个月就不能再录电费和水费了。'] : [],
    },
  ]
  return steps.map((step) => ({ ...step, state: stateOf(step.total, step.pending.length) }))
}

/** 第一个没做完的步骤；全做完（或没有在租房间）时为 undefined */
export const currentStep = (steps) => steps.find((step) => step.state !== 'done')
