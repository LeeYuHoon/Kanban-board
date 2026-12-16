"""Conservative classification: structured error events only, no usage estimates."""
import json

def classify(event):
    # Never infer exhausted quota from tokens consumed, assistant prose, or a 429 alone.
    values=[]
    def visit(value):
        if isinstance(value,dict):
            for k,v in value.items():
                if k in ('code','type','error_type','subtype') and isinstance(v,str):values.append(v.lower())
                elif isinstance(v,(dict,list)):visit(v)
        elif isinstance(value,list):
            for v in value:visit(v)
    visit(event)
    if any(v in ('insufficient_quota','usage_limit_reached','quota_exceeded','billing_hard_limit_reached') for v in values):return 'quota'
    if any(v in ('rate_limit_error','rate_limit_exceeded','rate_limited') for v in values):return 'rate_limit'
    if any(v in ('authentication_error','invalid_api_key','unauthorized') for v in values):return 'authentication'
    if 'validation_environment' in values:return 'validation_environment'
    return None
