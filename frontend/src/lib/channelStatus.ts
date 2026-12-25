// One plain-language status and next step per channel, shared by the overview and each channel page.
export type ChannelKey = 'website'|'whatsapp'|'phone'|'email';
export type Pane = 'setup'|'settings'|'campaigns'|'share'|'test'|'activity'|'quality'|'appearance'|'install'|'billing';
/** `label` names the finished state for a checklist; `task` says what to do next. */
export type Step = {done:boolean;label:string;task:string;pane?:Pane;waiting?:boolean};
export type ChannelStatus = {state:'live'|'paused'|'setup'|'waiting'|'unknown';title:string;next:string;pane:Pane|null;steps:Step[]};
type Preferences = {enabled:boolean;mode:string;privacy_confirmed:boolean};
type Readiness = {configured:boolean;recipients?:string[];in_plan?:boolean;checks?:Record<string,boolean>};

function summarise(steps:Step[],live:string):ChannelStatus {
  const next=steps.find(step=>!step.done);
  if(!next)return {state:'live',title:'Configured',next:live,pane:null,steps};
  return {state:next.waiting?'waiting':'setup',title:next.waiting?'Waiting for Vertex Seven':'Finish setup',next:next.task,pane:next.pane||null,steps};
}

export function hubStatus(channel:'phone'|'email',settings:Preferences,ready:Readiness,granted:boolean,worker:boolean,connected=true):ChannelStatus {
  const steps:Step[]=[
    {done:ready.in_plan!==false,label:channel==='phone'?'Scale plan':'Business or Scale plan',task:channel==='phone'?'Move to the Scale plan':'Move to the Business plan',pane:'billing'},
    {done:ready.configured,waiting:!ready.configured&&Boolean(ready.recipients?.length),label:channel==='phone'?'Phone number connected':'Support address connected',task:ready.recipients?.length?'A route is assigned. Check the remaining provider steps.':channel==='phone'?'Connect your phone number':'Connect your support address',pane:'setup'},
    {done:granted&&worker&&ready.checks?.permission!==false,label:'Approved by Vertex Seven',task:'We are approving this channel for you',waiting:true},
    {done:settings.privacy_confirmed,label:'Privacy notice confirmed',task:'Confirm your privacy notice',pane:'settings'},
    {done:settings.enabled,label:'Switched on',task:'Switch it on',pane:'settings'},
  ];
  if(ready.checks?.business_active===false)steps.unshift({done:false,label:'Active workspace',task:'Review workspace activation',pane:'billing'});
  const status=summarise(steps,settings.mode==='automatic'?'Answering routine questions automatically':channel==='phone'?'Taking messages for your team':'Drafting replies for you to approve');
  return status.state==='live'&&!connected?paused(status):status;
}

export function whatsappStatus(value:{ready:boolean;tenant_active:boolean;subscription_enabled:boolean;setup?:{public_https:boolean};providers:Record<string,{configured:boolean;recipients:string[]}>},connected=true):ChannelStatus {
  const providers=Object.values(value.providers);
  const status=summarise([
    {done:value.tenant_active&&value.subscription_enabled,label:'Plan includes WhatsApp',task:'Choose a plan with WhatsApp',pane:'billing'},
    {done:providers.some(row=>row.recipients.length>0),label:'Number connected',task:'Connect your WhatsApp number',pane:'setup'},
    {done:Boolean(value.ready&&providers.some(row=>row.configured&&row.recipients.length>0)&&value.setup?.public_https),label:'Connection finished by Vertex Seven',task:'We are finishing the connection for you',waiting:true},
  ],'Answering customers automatically');
  return status.state==='live'&&!connected?paused(status):status;
}

export function websiteStatus(origins:string[],mode='enabled'):ChannelStatus {
  const status=summarise([{done:origins.length>0,label:'Website approved',task:'Add your website address and install the chat',pane:'install'}],
    origins.length===1?'Allowed on '+origins[0].replace(/^https?:\/\//,''):'Allowed on '+origins.length+' website addresses');
  if(status.state==='live')status.title='Website approved';
  return mode==='enabled'?status:{...paused(status),next:mode==='temporary'?'Visitors see your email address instead':'Chat is hidden on your website'};
}

function paused(status:ChannelStatus):ChannelStatus {return {...status,state:'paused',title:'Paused',next:'New messages are not being answered',pane:null};}
