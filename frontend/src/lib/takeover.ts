import type {InboxMessage} from './conversationInbox';

export type Hold={scope:'chat'|'all';mine:boolean;name:string;seconds_left:number}|null;
export type Overview={included:boolean;can_reply:boolean;owner:boolean;all:Hold;chats:Record<string,Hold>};
export type LiveMessage={key:string;ts_utc:string;event_type:string;text:string;from_staff:boolean;state:string|null};
export type LiveChat={channel:string;hold:Hold;messages:LiveMessage[];window_seconds:number|null;visitor_seen_seconds:number|null};
export type ShownMessage=InboxMessage&{key?:string;state?:string|null};

export function duration(seconds:number):string {
  const minutes=Math.max(1,Math.ceil(seconds/60));
  if(minutes<60)return `${minutes} min`;
  const hours=Math.floor(minutes/60);
  return `${hours} hr${minutes%60?` ${minutes%60} min`:''}`;
}

export function author(message:{event_type:string;from_staff?:boolean}):string {
  if(message.event_type==='navigation_click')return 'Customer clicked a button';
  if(message.event_type==='msg_in')return 'Customer';
  return message.from_staff?'Your team':'AI assistant';
}

/** Keep loaded history and append the live copy of the newest messages. */
export function withLive(loaded:InboxMessage[],live:LiveMessage[]):ShownMessage[] {
  if(!live.length)return loaded;
  const start=live[0].ts_utc;
  // Button clicks are not part of the live copy, so keep them in their place.
  const kept=loaded.filter(message=>message.ts_utc<start||message.event_type==='navigation_click');
  const added=live.map((message,index)=>{
    const known=loaded.find(item=>item.event_type===message.event_type&&item.ts_utc===message.ts_utc&&item.text===message.text);
    return {...message,id:known?.id??-(index+1),channel:known?.channel??''};
  });
  return [...kept,...added].map((message,index)=>({message,index}))
    .sort((a,b)=>a.message.ts_utc.localeCompare(b.message.ts_utc)||a.index-b.index).map(item=>item.message);
}

const errors:Record<string,(holder:string)=>string>={
  takeover_held:holder=>`${holder||'A colleague'} already has this conversation.`,
  takeover_required:()=>'The AI has this conversation again. Take over before you reply.',
  takeover_not_in_plan:()=>'Replying to customers yourself is included in Business and Scale.',
  takeover_not_ready:()=>'Staff takeover is not available yet. The database update for it has not been applied.',
  whatsapp_window_closed:()=>'WhatsApp only allows replies within 24 hours of the customer’s last message. They need to message you again first.',
  conversation_not_found:()=>'This customer has not written in the last 24 hours, so you cannot reply here.',
  reply_must_be_text:()=>'Write a shorter message and try again.',
  request_conflict:()=>'That message was already sent. Refresh to check it.'
};
const refusals:Record<string,string>={
  opt_out:'Not sent. This customer asked not to receive WhatsApp messages.',
  channel_disabled:'Not sent. WhatsApp is switched off or paused for this business.',
  channel_not_entitled:'Not sent. WhatsApp is not active on this plan.',
  channel_route_changed:'Not sent. The WhatsApp number this customer wrote to is no longer connected to this business.'
};
export function failure(status:number,data:{error?:string;holder?:string|null}):string {
  const known=data.error&&Object.hasOwn(errors,data.error)?errors[data.error](data.holder||''):'';
  if(known)return known;
  if(status===401)return 'Your session expired. Sign in again.';
  if(status===403)return 'You do not have permission to reply to customers.';
  if(status===429)return 'Too many requests. Wait a moment and try again.';
  return 'That did not work. Check your connection and try again.';
}
export function sendProblem(state:string,reason?:string|null):string {
  if(state==='uncertain')return 'WhatsApp did not confirm this message. Check with the customer before sending it again.';
  if(state!=='failed')return '';
  return reason&&Object.hasOwn(refusals,reason)?refusals[reason]:'WhatsApp did not accept this message. It was not sent.';
}
export const stateLabel:Record<string,string>={sending:'Sending…',sent:'Sent',delivered:'Delivered',read:'Read',
  failed:'Not sent',uncertain:'Delivery not confirmed'};

export function takeoverClient(apiPrefix:string,tenant:string,csrf:string) {
  return async function call<T>(path:string,body?:unknown,signal?:AbortSignal):Promise<T> {
    const controller=new AbortController();
    const stop=()=>controller.abort();
    signal?.addEventListener('abort',stop);
    const timer=setTimeout(stop,20000);
    try {
      const response=await fetch(`${apiPrefix}/admin/api/takeover${path}?tenant=${encodeURIComponent(tenant)}`,{
        method:body===undefined?'GET':'POST',credentials:'same-origin',signal:controller.signal,
        headers:body===undefined?{}:{'Content-Type':'application/json','X-CSRF-Token':csrf},
        ...(body===undefined?{}:{body:JSON.stringify(body)})});
      const data=await response.json().catch(()=>({}));
      if(!response.ok)throw Object.assign(new Error(failure(response.status,data)),{code:data.error||'',status:response.status});
      return data as T;
    } finally {clearTimeout(timer);signal?.removeEventListener('abort',stop);}
  };
}
