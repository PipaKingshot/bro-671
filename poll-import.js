// Swordland availability poll import.
// The AI only copies names from the screenshots; this file matches them to players
// using the roster's name history, and asks the planner about anything uncertain.

// Nicknames people use in polls that are not roster names. Checked after real names.
const pollAliases={lala:5,quizzy:9,khaleesi:13,mythic:43};
const pollBands=[['yes_lt20','Available 0–20 TP'],['yes_20_40','Available 20–40 TP'],['yes_40_plus','Available 40+ TP'],['not_registered','Not registered for Summit'],['no','Can’t participate'],['maybe','Maybe']];
let pollDraft=null;

const pollKey=value=>String(value).normalize('NFKD').replace(/\p{M}/gu,'').replace(/[^\p{L}\p{N}]/gu,'').toLowerCase();
// Folds letters that screenshots and OCR often confuse, for close-match suggestions only.
const pollLooseKey=value=>pollKey(value).replace(/rn/g,'m').replace(/vv/g,'w').replace(/[il1|]/g,'l').replace(/0/g,'o');
const pollPreviousNames=x=>(x.nameHistory||[]).slice(0,-1).map(h=>h.name).filter(n=>pollKey(n)!==pollKey(x.p.nick_name));
const pollPlayers=()=>state.players.filter(x=>x.membership!=='former');

function aiPollPrompt(){return`Read the attached Swordland availability poll screenshots. For each of the six poll options, list every player name shown under it.

Return plain text in exactly this layout, keeping all six headings in this order even if an option has no names:

1 — Available 0–20 TP
name
name

2 — Available 20–40 TP

3 — Available 40+ TP

4 — Not registered for Summit

5 — Can't participate

6 — Maybe

Rules:
- Copy each name exactly as it appears, including symbols, accents and capital letters.
- One name per line. No numbers, bullets, vote counts, explanations or code blocks.
- If you can't read a name clearly, write your best reading and add (unclear) after it.
- If the same name appears twice under one option, list it once.`}
async function copyAiPollPrompt(){const button=$('#copyAiPollPrompt'),original=button?.textContent;await writeClipboard(aiPollPrompt());if(button){button.textContent='Prompt copied ✓';setTimeout(()=>button.textContent=original,1800)}}

// Every name key: who has it now and who had it before (with the date it changed).
function pollNameIndex(){const index=new Map(),entry=k=>index.get(k)||index.set(k,{current:new Map(),previous:new Map()}).get(k);pollPlayers().forEach(x=>{entry(pollKey(x.p.nick_name)).current.set(x.id,x.p.nick_name);const h=x.nameHistory||[];h.slice(0,-1).forEach((e,i)=>{if(pollKey(e.name)===pollKey(x.p.nick_name))return;entry(pollKey(e.name)).previous.set(x.id,{name:e.name,until:h[i+1]?.first_seen||null})})});index.delete('');return index}

function pollDistance(a,b){if(a===b)return 0;const row=Array.from({length:b.length+1},(_,i)=>i);for(let i=1;i<=a.length;i++){let prev=row[0];row[0]=i;for(let j=1;j<=b.length;j++){const tmp=row[j];row[j]=Math.min(row[j]+1,row[j-1]+1,prev+(a[i-1]===b[j-1]?0:1));prev=tmp}}return row[b.length]}

// Closest players to a name that could not be matched with certainty, best first.
function pollSuggestions(raw,limit=5){const loose=pollLooseKey(raw);if(!loose)return[];const scored=new Map();pollPlayers().forEach(x=>{[x.p.nick_name,...pollPreviousNames(x)].forEach(name=>{const k=pollLooseKey(name);if(!k)return;let d=pollDistance(loose,k);if(Math.min(loose.length,k.length)>=4&&(k.includes(loose)||loose.includes(k)))d=Math.min(d,1);const best=scored.get(x.id);if(best==null||d<best)scored.set(x.id,d)})});const limitFor=Math.max(1,Math.round(loose.length/3));return[...scored].filter(([,d])=>d<=limitFor).sort((a,b)=>a[1]-b[1]).slice(0,limit).map(([id])=>id)}

// Returns {id, how, note, suggestions}. Only ref, current, earlier and alias are certain.
function pollMatch(raw){const ref=String(raw).match(/\bref(?:erence)?\s*#?\s*(\d+)\b/i),refPlayer=ref&&pollPlayers().find(x=>x.id===Number(ref[1]));if(refPlayer)return{id:refPlayer.id,how:'Ref number'};const key=pollKey(raw),names=pollNameIndex().get(key);if(names?.current.size===1)return{id:[...names.current.keys()][0],how:'current name'};if(names?.current.size>1)return{id:null,note:'More than one player has this name now',suggestions:[...names.current.keys()]};if(names?.previous.size===1){const [id,h]=[...names.previous][0];return{id,how:`earlier name${h.until?`, changed ${h.until}`:''}`}}if(names?.previous.size>1)return{id:null,note:'More than one player used this name before',suggestions:[...names.previous.keys()]};const alias=pollAliases[key];if(alias&&pollPlayers().some(x=>x.id===alias))return{id:alias,how:'known nickname'};const suggestions=pollSuggestions(raw);const closest=suggestions[0]&&state.players.find(x=>x.id===suggestions[0]);return{id:null,note:closest?`Not an exact match. Closest: ${closest.p.nick_name}`:'No player with this name',suggestions}}

function pollImportLines(text){return text.replace(/\\+/g,'\n').replace(/(?=\b[1-6]\s*[–—−-]\s*(?:available|not\s+registered|unregistered|can(?:not|'t|’t)|no\b|maybe\b))/gi,'\n').split(/\r?\n/)}
// A heading must start with its option number, so player names are never read as headings.
function pollBand(line){const m=String(line).match(/^\s*([1-6])\s*[–—−.):-]\s*(.+)$/);if(!m)return null;const v=m[2].toLowerCase().replace(/\bto\b/g,'-');if(/maybe/.test(v))return'maybe';if(/not\s+registered|unregistered/.test(v))return'not_registered';if(/can(?:not|'t|’t| not)|\bno\b/.test(v))return'no';if(/40\s*(?:\+|plus)|(?:more\s+than|over)\s*40/.test(v))return'yes_40_plus';if(/20\s*[–—−-]\s*40/.test(v))return'yes_20_40';if(/\b0\s*[–—−-]\s*20|(?:under|less\s+than|fewer\s+than)\s*20/.test(v))return'yes_lt20';return null}

function parsePollText(text){let band=null,headings=0;const rows=[];pollImportLines(text).forEach(rawLine=>{const line=rawLine.replace(/[\\*_`]/g,'').trim();if(!line)return;const next=pollBand(line);if(next){band=next;headings++;return}if(!band||/^review\s*:/i.test(line))return;let name=line.replace(/^\s*[-•▪◦]\s*/,'').trim();const unclear=/\(\s*unclear\s*\)|\?\s*$/i.test(name);name=name.replace(/\(\s*unclear\s*\)/ig,'').replace(/\?+\s*$/,'').trim();if(!name)return;if(rows.some(r=>r.band===band&&pollKey(r.raw)===pollKey(name)))return;rows.push({raw:name,band,unclear})});return{rows,headings}}

function importPollResponses(){const text=$('#pollImportText')?.value.trim();if(!text){pollDraft={eventId:currentEventId,rows:[],message:'Paste the AI’s answer first.'};return render()}const {rows,headings}=parsePollText(text);if(!headings){pollDraft={eventId:currentEventId,rows:[],message:'No poll options were found. Each option must start with its number, for example “1 — Available 0–20 TP”. Use “Copy AI prompt” to get that layout.'};return render()}rows.forEach(r=>{const m=pollMatch(r.raw);Object.assign(r,m,{auto:m.id,needsCheck:!m.id||r.unclear});if(r.unclear&&m.id)r.note=`Marked unclear by the AI; matched by ${m.how}`;if(!m.id&&m.suggestions?.length)r.id=null});const seen=new Map();rows.forEach(r=>{if(!r.id)return;if(seen.has(r.id)){const first=seen.get(r.id);[first,r].forEach(x=>{x.needsCheck=true;x.note=`Same player as “${x===r?first.raw:r.raw}”${first.band===r.band?'':' under another option'}. Skip one of them.`})}else seen.set(r.id,r)});pollDraft={eventId:currentEventId,rows,message:''};render();$('#pollReview')?.scrollIntoView({block:'start'})}

function pollPlayerOptions(selected,suggestions=[]){const players=pollPlayers().slice().sort((a,b)=>a.p.nick_name.localeCompare(b.p.nick_name)),label=x=>`${esc(x.p.nick_name)}`,first=suggestions.map(id=>players.find(x=>x.id===id)).filter(Boolean);return`<option value="" ${selected?'':'selected'}>Skip this name</option>${first.length?`<optgroup label="Closest matches">${first.map(x=>`<option value="${x.id}" ${x.id===selected?'selected':''}>${label(x)}</option>`).join('')}</optgroup>`:''}<optgroup label="All players">${players.filter(x=>!first.includes(x)).map(x=>`<option value="${x.id}" ${x.id===selected?'selected':''}>${label(x)}</option>`).join('')}</optgroup>`}

function pollReviewRow(r,i){const band=pollBands.find(([k])=>k===r.band)?.[1]||r.band;return`<li class="poll-review-row ${r.needsCheck?'check':''}"><div><small>${esc(band)}</small><b>${esc(r.raw)}</b>${r.needsCheck?`<span class="poll-note">${esc(r.note||'Check this name')}</span>`:`<span class="poll-how">${esc(r.how)}</span>`}</div><label><span class="sr-only">Player for ${esc(r.raw)}</span><select data-poll-row="${i}">${pollPlayerOptions(r.id,r.suggestions)}</select></label></li>`}

function pollReviewPanel(){if(!pollDraft||pollDraft.eventId!==currentEventId)return'';if(pollDraft.message&&!pollDraft.rows.length)return`<section class="poll-review" id="pollReview"><p class="poll-msg" role="status">${esc(pollDraft.message)}</p><div class="planner-actions"><button type="button" data-poll-cancel>Close</button></div></section>`;const rows=pollDraft.rows.map((r,i)=>[r,i]),check=rows.filter(([r])=>r.needsCheck),auto=rows.filter(([r])=>!r.needsCheck),existing=Object.values(state.planner.availabilityResponses||{}).filter(v=>v!=='unknown').length;return`<section class="poll-review" id="pollReview"><div><p class="eyebrow">CHECK THE IMPORT</p><h3>${pollDraft.rows.length} names read · ${auto.length} matched · ${check.length} to check</h3><p>Nothing is saved until you press “Save import”. Pick the right player for each name below, or skip it.</p>${existing?`<p class="poll-warn">Saving replaces the availability already saved for ${esc(currentEventLabel)} (${existing} player${existing===1?'':'s'}). Players not in this import lose their availability and assignments for this event.</p>`:''}</div>${check.length?`<ol class="poll-review-list">${check.map(([r,i])=>pollReviewRow(r,i)).join('')}</ol>`:'<p class="poll-ok">Every name matched a player.</p>'}${auto.length?`<details class="poll-auto"><summary>Matched automatically (${auto.length})</summary><ol class="poll-review-list">${auto.map(([r,i])=>pollReviewRow(r,i)).join('')}</ol></details>`:''}${pollDraft.message?`<p class="poll-msg" role="status">${esc(pollDraft.message)}</p>`:''}<div class="planner-actions"><button type="button" class="primary-action" data-poll-save>Save import</button><button type="button" data-poll-cancel>Cancel</button></div></section>`}

async function savePollDraft(){if(!pollDraft||pollDraft.eventId!==currentEventId)return;const matched=new Map();pollDraft.rows.forEach(r=>{if(r.id&&!matched.has(r.id))matched.set(r.id,r.band)});if(!matched.size){pollDraft.message='No names are linked to a player yet.';return render()}const existingIds=Object.keys(state.planner.availabilityResponses||{}).filter(id=>state.planner.availabilityResponses[id]!=='unknown').map(Number);existingIds.filter(id=>!matched.has(id)).forEach(removePlayerFromPlan);state.planner.availabilityResponses={};state.planner.participantRoles={};matched.forEach((response,id)=>{state.planner.availabilityResponses[id]=response;if(response==='maybe')removePlayerFromCriticalRoles(id);else if(!isAvailableResponse(response))removePlayerFromPlan(id);const player=state.players.find(x=>x.id===id);state.planner.participantRoles[id]=player?.swordlandRole||'substitute'});await encryptPlanner();const skipped=pollDraft.rows.filter(r=>!r.id).length;pollDraft=null;const area=$('#pollImportText');if(area)area.value='';render();const note=document.createElement('p');note.className='poll-ok';note.setAttribute('role','status');note.textContent=`${matched.size} players saved for ${currentEventLabel}.${skipped?` ${skipped} name${skipped===1?'':'s'} skipped.`:''}`;$('.poll-import')?.append(note)}

document.addEventListener('change',e=>{const sel=e.target.closest('[data-poll-row]');if(!sel||!pollDraft)return;const row=pollDraft.rows[Number(sel.dataset.pollRow)];if(row)row.id=sel.value?Number(sel.value):null});
document.addEventListener('click',e=>{if(e.target.closest('[data-poll-save]'))return savePollDraft();if(e.target.closest('[data-poll-cancel]')){pollDraft=null;render()}});
