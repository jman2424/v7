/** Shapes and wording of the unified inbox. The server decides what each person may read. */
export type InboxMessage={id:number;ts_utc:string;channel:string;event_type:string;text:string;conversation_ref?:string|null;from_staff?:boolean;
  key?:string;state?:string|null;speaker?:string};
export type InboxThread={ref:string;channel:string;contact:string;title:string;preview:string;preview_from:string;status:string;
  attention:boolean;count:number;has_transcript:boolean;latest_utc:string};
export type InboxDetail={ref:string;channel:string;messages:InboxMessage[];has_transcript:boolean;next_before:number|null;status?:string};

export const channelNames:Record<string,string>={web:'Website',whatsapp:'WhatsApp',phone:'Phone',email:'Email'};
export const channelName=(channel:string)=>Object.hasOwn(channelNames,channel)?channelNames[channel]:channel;

type Tone='attention'|'danger'|'quiet';
const statuses:Record<string,[string,Tone]>={
  waiting:['Waiting for a reply','attention'],replied:['AI replied','quiet'],team_replied:['Your team replied','quiet'],activity:['Button click only','quiet'],
  review:['Held for review','attention'],failed:['Failed','danger'],uncertain:['Delivery unknown','danger'],working:['In progress','quiet'],closed:['Closed','quiet'],
  sent:['Reply sent','quiet'],delivered:['Reply delivered','quiet'],bounced:['Reply bounced','danger'],complained:['Marked as spam','danger'],
  playback_requested:['Playback unconfirmed','quiet'],answer_ready:['Playback unconfirmed','quiet'],
  in_progress:['May be in progress','attention'],no_speech:['No speech recognised','quiet'],no_transcript:['No transcript','quiet']
};
export function threadStatus(status:string):{label:string;tone:Tone} {
  const [label,tone]=Object.hasOwn(statuses,status)?statuses[status]:['Status unknown','quiet' as Tone];
  return {label,tone};
}

export function threadTitle(thread:Pick<InboxThread,'channel'|'contact'|'title'|'count'>):string {
  if(thread.contact)return thread.contact;
  // Only a saved turn can tell a withheld number from one V7 never stored.
  if(thread.channel==='phone')return thread.count?'Caller, number withheld':'Phone call';
  return thread.title||(thread.channel==='email'?'Email enquiry':'Customer conversation');
}
const previewNames:Record<string,string>={assistant:'AI: ',team:'Your team: ',draft:'Draft: '};
export function threadPreview(thread:InboxThread):string {
  if(thread.preview)return (previewNames[thread.preview_from]||'')+thread.preview;
  // The status already says why these calls have no words.
  if(['in_progress','no_speech','no_transcript'].includes(thread.status))return '';
  return thread.channel==='phone'?transcriptGap(thread.status).title:thread.channel==='email'?'No message text saved':'No message text';
}

/** Why a call has nothing to read. Recorded activity is never described as a transcript. */
export function transcriptGap(status:string|undefined):{title:string;detail:string} {
  if(status==='in_progress')return {title:'No words saved yet',detail:'This call may still be in progress. What the caller asks appears here once it is recognised.'};
  if(status==='no_speech')return {title:'No speech recognised',detail:'The call was answered, but no words were recognised, so there is nothing to read.'};
  return {title:'No transcript for this call',detail:'V7 recorded the call but has no words saved for it. The caller may not have asked a question, or the words passed your retention period.'};
}

const speakers:Record<string,string>={customer:'Customer',assistant:'AI assistant',team:'Your team',draft:'AI draft'};
export function speakerName(message:InboxMessage,channel:string):string {
  if(message.event_type==='navigation_click')return 'Customer clicked a button';
  if(message.event_type==='draft')return speakers.draft;
  if(message.event_type==='msg_in')return channel==='phone'?'Caller':speakers.customer;
  return message.from_staff||message.speaker==='team'?speakers.team:speakers.assistant;
}
const evidence:Record<string,string>={
  unclear:'Speech was unclear. Check these words with the caller.',text_missing:'No message text is saved for this.',
  playback_requested:'Playback requested. V7 cannot confirm the caller heard it.',answer_ready:'Answer prepared. No playback record is available.',
  sending:'Waiting to send.',sent:'Sent. Delivery is not confirmed yet.',delivered:'Delivered.',bounced:'Bounced. The customer did not receive it.',
  complained:'The customer marked this as spam.',failed:'Not delivered.',uncertain:'Delivery unknown. Check before sending it again.',
  transfer_requested:'The call was passed to your team number. No outcome is recorded.',transfer_connected:'The call was connected to your team.',
  transfer_missed:'The call was passed to your team number, but nobody answered.',
  held_needs_review:'Held for review. Your team needs to follow up.',held_failed:'This could not be completed. Your team needs to follow up.',
  held_uncertain:'The outcome is unknown. Check before following up.'
};
export function messageEvidence(message:InboxMessage,channel:string):string {
  const state=message.state||'';
  if(state==='draft')return channel==='phone'?'Draft only. Not recorded as played to the caller.':'Draft only. Not sent.';
  return Object.hasOwn(evidence,state)?evidence[state]:'';
}

/** Merge a fresh first page into the loaded list without dropping older conversations. */
export function mergeThreads(loaded:InboxThread[],fresh:InboxThread[]):InboxThread[] {
  const known=new Set(fresh.map(thread=>thread.ref));
  return [...fresh,...loaded.filter(thread=>!known.has(thread.ref))]
    .sort((a,b)=>Date.parse(b.latest_utc)-Date.parse(a.latest_utc)||a.ref.localeCompare(b.ref));
}

export function shortTime(value:string,now=new Date()):string {
  const date=new Date(value);
  if(Number.isNaN(date.getTime()))return 'Time unavailable';
  if(date.toDateString()===now.toDateString())return date.toLocaleTimeString([],{hour:'2-digit',minute:'2-digit'});
  return date.toLocaleDateString([],date.getFullYear()===now.getFullYear()?{day:'numeric',month:'short'}:{day:'numeric',month:'short',year:'numeric'});
}
