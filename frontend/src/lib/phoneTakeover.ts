import {duration} from './takeover';

export type ActiveCall={ref:string|null;started_utc:string;with_team:boolean};
export type ActiveCalls={phone:'on'|'off';calls:ActiveCall[];takeover:{available:boolean;reason?:string;modes?:string[]};team_number:boolean};
export type PhoneCallState={live:boolean;title:string;detail:string;refusal:string};

export const TAKEOVER_HASH='#take-over-call';
const VOICE_PAGES=['','/home'];

/** Microphone and Twilio access come with the first document, not with later in-app navigation. */
export function loadedForVoice(documentUrl:string,base:string):boolean {
  try{return VOICE_PAGES.includes(new URL(documentUrl).pathname.replace(/\.html$/,'').replace(/\/$/,'').slice(base.length));}
  catch{return true;}
}

const REFUSALS:Record<string,string>={
  inactive:'This call has ended or was already passed on.',
  already_transferred:'This call was already passed on.',
  disabled:'Phone answering is switched off or paused, so V7 cannot transfer this call.',
  device_unavailable:'Browser answering is not set up for this phone line.',
  expired_device:'The browser connection took too long. Try again.',
  wrong_device:'The browser connection did not match this call. Try again.',
  unsafe_destination:'The team number cannot take this call. Check it in Phone settings.',
  no_message_capacity:'This call has reached its limit, so it cannot be transferred.',
  call_turn_limit:'This call has reached its limit, so it cannot be transferred.',
  channel_daily_limit:'The daily phone limit has been reached, so this call cannot be transferred.',
  line_changed:'This phone line is no longer connected to this business.',
};
/** V7 refused before asking the provider to move the call, so the AI still has it. */
export const refusalText=(reason:string)=>(Object.hasOwn(REFUSALS,reason)?REFUSALS[reason]:'V7 could not transfer this call.')+' Nothing was changed.';

/** Twilio's 201xx codes mean it rejected the signing key behind the browser's access token. */
export const voiceErrorText=(code?:number)=>(code&&code>=20100&&code<20200
  ?'Twilio rejected the voice key for this phone line. Check V7_VOICE_KEYS_JSON.'
  :'Could not connect this browser to Twilio.')+' Nothing was changed.';

type BrowserCall={on(event:string,listener:(value?:{code?:number})=>void):unknown;status():string};
type CallWatch={connected():void;reconnecting():void;ended(text:string):void};
/** Twilio reports some errors on calls that stay up, so only a closed call counts as ended. */
export function followCall(call:BrowserCall,watch:CallWatch,now=()=>Date.now()):void {
  let started=0, code:number|undefined, over=false;
  const end=()=>{
    if(over)return;over=true;
    const problem=code?` Twilio error ${code}.`:'';
    watch.ended(started?`Browser call ended after ${Math.round((now()-started)/1000)} seconds.${problem}`:`The browser call ended before it connected.${problem}`);
  };
  call.on('accept',()=>{started=now();watch.connected();});
  call.on('reconnecting',error=>{code=error?.code;watch.reconnecting();});
  call.on('reconnected',()=>{code=undefined;watch.connected();});
  call.on('error',error=>{code=error?.code;if(call.status()==='closed')end();});
  for(const event of ['disconnect','cancel','reject'])call.on(event,end);
}

/** One microphone stream for the whole call. Opening it twice can prompt again or switch it off. */
export function sharedMicrophone(first:MediaStream,open:(constraints:MediaStreamConstraints)=>Promise<MediaStream>) {
  return (constraints:MediaStreamConstraints)=>first.getAudioTracks().some(track=>track.readyState==='live')?Promise.resolve(first):open(constraints);
}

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
