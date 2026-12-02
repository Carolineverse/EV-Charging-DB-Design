import {describe,it,expect} from 'vitest'
import {feedbackFormError,feedbackStatus,feedbackTime,type FeedbackRow} from './feedback'
describe('服务反馈',()=>{
 it('时间不显示数据库小数秒，缺失时间不猜填',()=>{expect(feedbackTime('2026-12-02T12:30:00.123000')).toBe('2026-12-02 12:30:00');expect(feedbackTime(null)).toBe('—')})
 it('报障至少选到桩，不能无响应进入下一步',()=>{expect(feedbackFormError('FAULT_REPORT',null,null,'枪头破损',0)).toBe('请选择场站和充电桩')})
 it('未成功充电也能报障',()=>{expect(feedbackFormError('FAULT_REPORT',null,'P1','无法启动',0)).toBe('')})
 it('评价需订单、整数星级和内容',()=>{expect(feedbackFormError('REVIEW',null,null,'满意',5)).toBeTruthy();expect(feedbackFormError('REVIEW','1',null,'满意',2.5)).toBeTruthy();expect(feedbackFormError('REVIEW','1',null,' ',5)).toBeTruthy();expect(feedbackFormError('REVIEW','1',null,'满意',5)).toBe('')})
 it('评价保存使用评价已提交，避免显示仍需客服办理',()=>{expect(feedbackStatus({feedback_type:'REVIEW',status:'CLOSED'} as FeedbackRow)).toBe('评价已提交')})
})
