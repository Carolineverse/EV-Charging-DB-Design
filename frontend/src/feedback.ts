export type FeedbackKind = 'FAULT_REPORT'|'COMPLAINT'|'REVIEW'
export const feedbackKinds: Record<FeedbackKind,string> = {FAULT_REPORT:'设备报障',COMPLAINT:'服务投诉',REVIEW:'服务评价'}
export const feedbackStates: Record<string,string> = {SUBMITTED:'待分派',ASSIGNED:'待受理',PROCESSING:'处理中',CLOSED:'已结束'}
export const feedbackEvents: Record<string,string> = {WEB_FEEDBACK_SUBMIT:'提交反馈',WEB_FEEDBACK_ASSIGN:'分派客服',WEB_FEEDBACK_RECEIVE:'客服受理',WEB_FEEDBACK_LINK:'关联核实告警',WEB_FEEDBACK_REPLY:'最终回复并结束'}
export function feedbackTime(value:unknown,_field?:string){return typeof value==='string'?value.replace('T',' ').replace(/\.\d+$/,''):'—'}
export interface FeedbackRow {feedback_id:string;feedback_type:FeedbackKind;station_id:string|null;station_name?:string|null;pile_id:string|null;gun_id:string|null;order_id?:string|null;rating?:number|null;content?:string;status:string;created_at:string;closed_at?:string|null;reply_content?:string|null;replied_at?:string|null;assigned_staff_id?:string|null}
export interface FeedbackPage {items:FeedbackRow[];total:number;page:number;enabled:boolean}
export interface FeedbackDetail {feedback:FeedbackRow;feedback_hash:string;evidence_hash?:string;problem:string|null;enabled?:boolean;can_assign?:boolean;can_receive?:boolean;can_reply?:boolean;can_link?:boolean;staff?:{staff_id:string;staff_name:string}[];alarms?:{alarm_id:string;status:string;problem:string|null;resolution?:string|null}[];events?:{action_code:string;occurred_at:string}[]}
export interface FeedbackOrder {order_id:string;station_id:string;station_name:string;pile_id:string;gun_id:string;end_time:string|null;review_problem:string|null;context_problem:string|null}
export interface FeedbackOptions {stations:{station_id:string;station_name:string}[];piles:{pile_id:string}[];guns:{gun_id:string;gun_sequence:number}[];orders:FeedbackOrder[];total:number;page:number;enabled:boolean;types:FeedbackKind[]}
export function feedbackFormError(kind:FeedbackKind,order:string|null,pile:string|null,content:string,rating:number){
 if(kind==='REVIEW'&&!order)return '请选择本人已结束的订单'
 if(kind==='FAULT_REPORT'&&!pile)return '请选择场站和充电桩'
 if(kind==='REVIEW'&&(!Number.isInteger(rating)||rating<1||rating>5))return '请选择1～5星评分'
 if(!content.trim())return '请填写反馈内容'
 return ''
}
export function feedbackStatus(row:{feedback_type?:unknown;status?:unknown}){return row.feedback_type==='REVIEW'&&row.status==='CLOSED'?'评价已提交':feedbackStates[String(row.status)]??'待核实'}
