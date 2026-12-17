import type { DispatchAttribution } from "./turns";
const show=(value:string|number|null|undefined)=>value==null?"NOT_RECORDED":String(value);

export function DispatchMetadata({value}:{value:DispatchAttribution|null|undefined}){
  if(!value)return <p>Model attribution: NOT_RECORDED</p>;
  return <div className="dispatch-metadata">
    <strong>{value.model??"Model not recorded or withheld"}</strong> · {show(value.provider_kind)}<br/>
    <small>{show(value.workload)} · {show(value.routing_mode)} · registry revision {show(value.registry_revision)}</small><br/>
    Configured timeout: {value.configured_timeout_seconds==null?"NOT_RECORDED":value.configured_timeout_seconds+" s"} · thinking: {show(value.configured_thinking)}<br/>
    Context: {value.context_chars} characters · requested output limit: {show(value.requested_output_tokens)} tokens<br/>
    Reported input / output tokens: {show(value.input_tokens_reported)} / {show(value.output_tokens_reported)}<br/>
    <small>Profile {show(value.profile_id)} · provider {show(value.provider_id)}</small>
  </div>;
}
