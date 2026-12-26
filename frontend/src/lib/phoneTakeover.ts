import {duration} from './takeover';

export type ActiveCall={ref:string|null;started_utc:string;with_team:boolean};
export type ActiveCalls={phone:'on'|'off';calls:ActiveCall[];takeover:{available:boolean;reason?:string;modes?:string[]};team_number:boolean};
export type PhoneCallState={live:boolean;title:string;detail:string;refusal:string};

/** Words for the live-call strip. It never claims a call was taken over, or that one is certainly open. */
export function phoneCallState(data:ActiveCalls|undefined,failed:boolean,now=Date.now()):PhoneCallState {
  if(failed)return {live:false,title:'Call status is unavailable',detail:'V7 could not check for phone calls.',refusal:'Call status could not be checked, so there is nothing to take over.'};
  if(!data)return {live:false,title:'Checking for phone calls',detail:'This takes a moment.',refusal:'Still checking for calls.'};
  if(data.calls.length){
    const [call]=data.calls, several=data.calls.length>1;
    const age=duration(Math.max(0,(now-Date.parse(call.started_utc))/1000));
    const next=call.with_team?'A transfer was requested. Check the call for the outcome.':
      data.takeover.available?'Choose a call and how to answer. V7 will check the call before transferring.':
      `You cannot take over a live call from the dashboard yet, so the AI keeps answering.${data.team_number?' Callers can press 0 to reach your team.':''}`;
    return {live:true,title:several?`${data.calls.length} phone calls may be in progress`:'A phone call may be in progress',
      detail:`${several?'The latest started':'Started'} ${age} ago. ${next}`,
      refusal:call.with_team?'This call has already been passed to your team number.':'Takeover needs an authorized account and a configured team number or browser voice key.'};
  }
  if(data.phone==='off')return {live:false,title:'Phone answering is off',detail:'There are no calls to take over while the phone channel is off.',refusal:'Phone answering is off, so there is no call to take over.'};
  return {live:false,title:'No active phone call',detail:'When V7 detects a customer on the phone, the call appears here.',refusal:'There is no active phone call to take over.'};
}
