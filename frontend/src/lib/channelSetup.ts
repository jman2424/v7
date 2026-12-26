/** Owner-entered connection details. These are requests, never proof of number ownership. */
export type SetupChannel = 'phone'|'whatsapp'|'both';
export type Provider = 'meta'|'twilio';
type SupportItem = {kind:string;message:string;state:string};
const names:Record<SetupChannel,string> = {
  phone:'Phone', whatsapp:'WhatsApp', both:'Phone and WhatsApp'
};
export const setupName=(channel:SetupChannel)=>names[channel];

export function setupNumber(value:unknown) {
  if (typeof value!=='string') return '';
  const number=value.trim().replace(/[ ().-]/g,'').replace(/^00/,'+');
  return /^[+][1-9][0-9]{7,14}$/.test(number)?number:'';
}

export function relatesTo(row:SupportItem,channel:SetupChannel) {
  if(row.kind!=='setup')return false;
  const heading=row.message.split('\n',1)[0];
  return (Object.keys(names) as SetupChannel[]).some(key=>
    (key===channel||key==='both'||channel==='both') && heading===names[key]+' connection request');
}

export function setupMessage(channel:SetupChannel,existing:boolean,number:string,region:string,provider:Provider) {
  const clean=setupNumber(number);
  if (existing&&!clean) throw new Error('Include the country code, for example +44 7700 900123.');
  if (!region.trim() || /[\r\n]/.test(region) || region.length>80) throw new Error('Enter a country or region.');
  return [setupName(channel)+' connection request',
    existing?'Keep existing number: '+clean:'Request a new number',
    'Country or region: '+region.trim(),
    ...(channel!=='phone'?['WhatsApp provider: '+(provider==='meta'?'Meta Cloud API':'Twilio')]:[]),
    ...(channel==='both'?['Check eligibility for both channels and confirm costs before any changes.']:[])
  ].join('\n');
}
