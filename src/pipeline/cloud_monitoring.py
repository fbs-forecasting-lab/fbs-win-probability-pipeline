"""Private immutable monitoring and alerts; no training, inference or source capture.

After every finished weekly execution an EventBridge rule invokes after_run, which checks the
execution and, for a successful run, builds the monitoring report. Warning and critical alerts are
also sent as short emails through the alert topic.
"""

import csv
from datetime import timedelta
import io
import json
import os
from pathlib import Path
import re
import tempfile

import boto3
from botocore.config import Config

from src.features import games
from src.models import baseline
from src.pipeline import alert_notice, cloud_modeling, model_contract, weekly_contract
from src.pipeline.cloud_preparation import verify_origin
from src.pipeline.cloud_weekly import checked_stage
from src.pipeline import monitor_contract as contract, monitoring_metrics as metrics, monitoring_view
from src.pipeline.monitor_storage import MonitorStore, alert, completion, publish, verified_object
from src.pipeline.cloud_ingestion import create_once
from src.pipeline.run_contract import ContractError, STATUS, digest, encode

CONFIG = Config(connect_timeout=5,read_timeout=60,retries={'total_max_attempts':1})


def csv_rows(content): return list(csv.DictReader(io.StringIO(content.decode())))


def model_evidence(store, reference):
    """Verify the protected producer bundle without ever deserializing model bytes."""
    ledger = store.prefix+'/cloud-modeling/training/'+reference['training_token_sha256']
    raw = verified_object(store,ledger+'/complete.json',reference['training_receipt_sha256']);receipt = baseline.read_json(raw)
    baseline.check_status(receipt)
    request = model_contract.validate(receipt['request'],'training');token,model_id,release = model_contract.identities(request,reference)
    if token != reference['training_token_sha256'] or model_id != reference['model_id'] or receipt['state'] != 'completed':
        raise ContractError('Protected model identity differs.')
    claim = verified_object(store,ledger+'/claim.json',receipt['claim_sha256'])
    if baseline.read_json(claim) != {'schema_version':1,'model_id':model_id,'request':request,'implementation_sha256':release,'versions':baseline.versions()}:
        raise ContractError('Protected model claim differs.')
    base = store.prefix+'/cloud-modeling/models/'+model_id
    artifacts = {n:verified_object(store,base+'/'+n,receipt['artifact_sha256'][n]) for n in model_contract.MODEL_FILES}
    metadata = cloud_modeling.verify_bundle(artifacts,model_id,request,release)
    if receipt != cloud_modeling.model_completion(request,model_id,token,release,claim,metadata,artifacts,base):
        raise ContractError('Protected model receipt does not match its bundle.')
    return metadata,baseline.read_json(artifacts['evaluation.json'])


def inputs(store, request):
    ref = request['weekly_reference'];base = store.prefix+'/weekly/runs/'+ref['run_token_sha256']
    verified_object(store,base+'/complete.json',ref['summary_sha256']);weekly = checked_stage(store,base)
    selected = weekly_contract.validate(weekly['request']);token,run_id = weekly_contract.identity(selected)
    if token != ref['run_token_sha256'] or weekly['run_id'] != run_id or weekly.get('workflow_completed') is not True or weekly['state'] not in ('withheld','completed'):
        raise ContractError('Monitoring requires a verified completed weekly processing result.')
    if weekly['model_reference'] != request['model_reference'] or selected['model_reference'] != request['model_reference']:
        raise ContractError('Weekly input and selected protected model differ.')
    metadata,evaluation = model_evidence(store,request['model_reference'])
    def read(name):
        key=base+'/'+name
        if key not in weekly['artifact_sha256']: raise ContractError('Required monitoring input is not bound by the weekly summary.')
        return verified_object(store,key,weekly['artifact_sha256'][key])
    training = read('preparation/dataset/train.csv')
    if digest(training) != metadata['dataset_artifact_sha256']['train.csv']: raise ContractError('Training reference differs from the protected model.')
    rows=baseline.read_json(read('preparation/rows.json'))['rows'];predictions=csv_rows(read('inference/predictions.csv'))
    if len(rows)!=len(predictions) or any(any(str(a[k])!=str(b[k]) for k in ('game_id','season','week','home_id','away_id','cutoff')) for a,b in zip(rows,predictions)):
        raise ContractError('Feature and prediction row identities differ.')
    provenance=baseline.read_json(read('preparation/provenance.json'))
    return {'weekly':weekly,'metadata':metadata,'evaluation':evaluation,'training':csv_rows(training),'rows':rows,
            'predictions':predictions,'eligibility':baseline.read_json(read('preparation/eligibility.json')),
            'quality':baseline.read_json(read('preparation/normalized/2026/quality_report.json')),
            'source':provenance['sources']['2026']['source']}


def later_outcomes(store, request, scoring_source, cutoff):
    rows,lineage=[],[]
    with tempfile.TemporaryDirectory(prefix='monitor-labels-') as temporary:
        for index,ref in enumerate(request['outcome_sources']):
            path=store.download_raw(2026,ref['manifest_name'],Path(temporary)/str(index));snapshot=games.load_snapshot(path);source=snapshot.source
            if any(source[k]!=ref[k] for k in ('raw_sha256','manifest_sha256')): raise ContractError('Outcome snapshot hash mismatch.')
            observed=source['retrieved_at']
            if not metrics.instant(scoring_source['retrieved_at']) < metrics.instant(observed) <= metrics.instant(request['as_of']) or metrics.instant(observed) <= metrics.instant(cutoff):
                raise ContractError('Outcomes must be later observations after scoring input/cutoff and no later than as_of.')
            origin=verify_origin(store,ref,source,(path.parent/source['raw_file']).read_bytes(),path.read_bytes())
            normalized,exclusions,quality=games._normalize(snapshot)
            for row in normalized:
                rows.append(dict(row,game_id=str(row['id']),observed_at=observed))
            lineage.append({'reference':ref,'source':source,'origin':origin,'counts':quality['counts']})
    return rows,lineage


def selected_review(store, reference, analysis_sha256):
    if reference is None:return 'not_selected'
    key=store.prefix+'/monitoring/alerts/'+reference['alert_id']+'/reviews/'+str(reference['sequence']).zfill(3)+'.json'
    result=baseline.read_json(verified_object(store,key,reference['sha256']))
    if result['alert_id']!=reference['alert_id'] or result['sequence']!=reference['sequence']:raise ContractError('Review reference differs.')
    original=baseline.read_json(store._get(store.prefix+'/monitoring/alerts/'+reference['alert_id']+'/alert.json'))
    if original['evidence'].get('analysis_sha256')!=analysis_sha256:raise ContractError('Selected review belongs to another analysis.')
    return 'selected_alert_'+result['action']


REVIEWABLE_CODE=re.compile(r'distribution_change_[a-z0-9_]{1,60}')
NOTE_FIELDS=frozenset({'schema_version','kind','covered_codes','maximum_severity','source_report_sha256','alert_ids',
                       'observed','explanation','decision','investigate_if','expires_at'})
SEVERITY_RANK={'info':0,'warning':1,'critical':2}


def reviewed_warnings(store, configured, as_of):
    """Return ({code: (review_id, maximum_severity)}, summary) for approved, unexpired drift reviews.

    configured is the REVIEWED_WARNINGS JSON: a list of {"note": {...}, "closing_reviews": [{alert_id, sequence,
    sha256}]}. The review ID is the SHA-256 of the canonical note. A note covers its codes only while as_of is
    before expires_at and only when, for every code, a recorded review with that exact hash closed a genuine
    warning alert of that code with reason expected_change (a genuine change, explained, no action needed) and
    listed the review ID among its evidence hashes. Any other closing reason, false_positive included, covers nothing.
    Only distribution_change_* codes can be covered. Anything that does not verify covers nothing, so the
    warning is emailed as before; the summary says why.
    """
    covered,summary={},[]
    try:entries=json.loads(configured) if isinstance(configured,str) else configured
    except ValueError:return covered,[{'state':'invalid','reason':'unparseable_configuration'}]
    if not isinstance(entries,list) or len(entries)>5:return covered,[{'state':'invalid','reason':'malformed_configuration'}]
    for entry in entries:
        item={'review_id':None,'state':'invalid'};summary.append(item)
        try:
            if not isinstance(entry,dict) or set(entry)!={'note','closing_reviews'}:raise ContractError('malformed_entry')
            note,refs=entry['note'],entry['closing_reviews']
            if (not isinstance(note,dict) or set(note)!=NOTE_FIELDS or type(note['schema_version']) is not int
                    or note['schema_version']!=1 or note['kind']!='reviewed_warning_note'):raise ContractError('malformed_note')
            codes=note['covered_codes']
            if (not isinstance(codes,list) or not codes or len(set(map(str,codes)))!=len(codes)
                    or not all(isinstance(c,str) and REVIEWABLE_CODE.fullmatch(c) for c in codes)):raise ContractError('unsupported_codes')
            if note['maximum_severity']!='warning':raise ContractError('unsupported_severity')
            model_contract.hex_id(note['source_report_sha256'])
            expires=games._utc_timestamp(note['expires_at'])
            review_id=digest(encode(note));item.update(review_id=review_id,covered_codes=sorted(codes),expires_at=expires)
            if metrics.instant(as_of)>=metrics.instant(expires):item['state']='expired';continue
            if not isinstance(refs,list) or not 1<=len(refs)<=10:raise ContractError('malformed_review_references')
            verified=set()
            for ref in refs:
                if (not isinstance(ref,dict) or set(ref)!={'alert_id','sequence','sha256'} or type(ref['sequence']) is not int
                        or not 1<=ref['sequence']<100):raise ContractError('malformed_review_reference')
                model_contract.hex_id(ref['alert_id']);model_contract.hex_id(ref['sha256'])
                base=store.prefix+'/monitoring/alerts/'+ref['alert_id']
                review=json.loads(verified_object(store,base+'/reviews/'+str(ref['sequence']).zfill(3)+'.json',ref['sha256']))
                if (review.get('alert_id')!=ref['alert_id'] or review.get('sequence')!=ref['sequence'] or review.get('action')!='closed'
                        or review.get('reason')!='expected_change' or review.get('simulation') is not False
                        or review_id not in review.get('evidence_hashes',[])):raise ContractError('review_not_approved')
                original=json.loads(store._get(base+'/alert.json'))
                if (not isinstance(original,dict) or original.get('alert_id')!=ref['alert_id']
                        or digest(encode({k:v for k,v in original.items() if k!='alert_id'}))!=ref['alert_id']
                        or original.get('simulated') is not False or original.get('severity')!='warning'
                        or original.get('code') not in codes):raise ContractError('reviewed_alert_mismatch')
                verified.add(original['code'])
            if verified!=set(codes):raise ContractError('code_without_closing_review')
            item['state']='active'
            for code in codes:covered.setdefault(code,(review_id,note['maximum_severity']))
        except Exception as exc:
            item['reason']=str(exc) if isinstance(exc,ContractError) else type(exc).__name__
    return covered,summary


def report_run(event, store, reviewed='[]'):
    """Build one monitoring report. reviewed is the REVIEWED_WARNINGS configuration (see reviewed_warnings)."""
    stage,base,request='request_validation',None,None
    try:
        request=contract.validate_report(event);store._private_bucket()
        base=store.prefix+'/monitoring/runs/'+digest(request['run_token'].encode())
        identity={'request':request,'implementation_sha256':contract.implementation_hash(),'policy':contract.POLICY}
        claim=encode(identity);stage='report_claim'
        if store._get(base+'/claim.json',optional=True) is None:create_once(store,base+'/claim.json',claim)
        if store._get(base+'/claim.json')!=claim:raise ContractError('Monitoring token conflicts with request, policy or implementation.')
        stage='verified_inputs';data=inputs(store,request)
        stage='outcome_verification';outcomes,lineage=later_outcomes(store,request,data['source'],data['weekly']['request']['forecast_cutoff'])
        stage='monitor_analysis'
        quality=metrics.quality(data['quality'],data['eligibility'],data['rows'],data['predictions'],data['source']['retrieved_at'],request['as_of'])
        drift=metrics.distributions(data['training'],data['rows'])
        performance=metrics.performance(data['predictions'],outcomes,request['windows'],request['as_of'],data['evaluation'])
        issues=list(quality['issues'])
        for name,feature in drift.get('features',{}).items():
            if feature['changed']:issues.append({'code':'distribution_change_'+name,'severity':'warning','count':feature['scoring_n']})
        for index,window in enumerate(performance.get('windows',[])):
            if window['state']=='measured' and (window['metrics']['brier_score']-data['evaluation']['model']['brier_score']>contract.POLICY['brier_increase'] or window['metrics']['log_loss']-data['evaluation']['model']['log_loss']>contract.POLICY['log_loss_increase']):
                issues.append({'code':'performance_change_window_'+str(index),'severity':'warning','count':window['matched']})
        records=[]
        analysis_sha256=digest(encode({k:v for k,v in request.items() if k not in ('run_token','review_reference')}|{'policy':contract.POLICY}))
        covered,coverage=reviewed_warnings(store,reviewed,request['as_of'])
        for issue in issues:
            record=alert(store,{'analysis_sha256':analysis_sha256,'weekly_reference':request['weekly_reference'],
                'as_of':request['as_of'],'measure':issue},issue['code'],issue['severity'],
                'Inspect source versions, sample sizes and evidence. Human review required; do not retrain or approve forecasts automatically.',simulated=request['evidence_mode']=='synthetic_test')
            # A reviewed repeat is still recorded and listed, but not emailed; a higher severity is always emailed.
            if issue['code'] in covered and SEVERITY_RANK[issue['severity']]<=SEVERITY_RANK[covered[issue['code']][1]]:
                record=dict(record,notice='suppressed',review_id=covered[issue['code']][0])
            records.append(record)
        report=dict(STATUS,request=request,policy=contract.POLICY,source_identities=data['weekly']['artifact_sha256'],
            training_seasons=data['metadata']['training_seasons'],training_n=data['metadata']['counts']['train'],
            model_reference=request['model_reference'],outcome_lineage=lineage,pipeline_state=data['weekly']['state'],
            quality=quality,distributions=drift,performance=performance,alerts=records,reviewed_warnings=coverage,
            review_state=selected_review(store,request['review_reference'],analysis_sha256),operational_forecast_approved=False,
            limitations=['Distribution changes are not concept drift.','Missing labels are not zero error.',
                         'Historical publication and operational approval remain unverified.'])
        view=monitoring_view.stakeholder(report)
        stage='report_publication'
        artifacts={'report.json':encode(report),'stakeholder.json':encode(view),'display.html':monitoring_view.render(view)}
        result=dict(STATUS,state='completed',request=request,implementation_sha256=identity['implementation_sha256'],
            report_sha256=digest(artifacts['report.json']),alert_references=records,operational_forecast_approved=False)
        old=completion(store,base)
        if old is not None:
            expected=dict(result,artifact_sha256={base+'/'+n:digest(v) for n,v in artifacts.items()})
            if old!=expected:raise ContractError('Completed monitoring result conflicts; no repair allowed.')
            return old
        return publish(store,base,artifacts,result)
    except Exception as exc:
        result=dict(STATUS,state='failed',stage=stage,error_type=type(exc).__name__,message='Monitoring stopped; evidence preserved; no forecasts or models changed.')
        if request is not None:
            try:result['alert_reference']=alert(store,{'request_sha256':digest(encode(request)),'stage':stage,'error_type':type(exc).__name__},'monitoring_processing_failure','critical','Inspect verified inputs and private execution evidence; never bypass integrity checks.',simulated=request['evidence_mode']=='synthetic_test')
            except Exception:pass
        return result


def execution_run(event, store, states, approved_machine, *, simulated=False):
    """Detect application failure objects even when the Lambda task succeeded."""
    try:
        fields={'operation','schema_version','execution_arn'}
        if not isinstance(event,dict) or set(event)!=fields or event['operation']!='execution' or type(event['schema_version']) is not int or event['schema_version']!=1:raise ContractError('Invalid execution-monitor request.')
        expected=approved_machine.replace(':stateMachine:',':execution:')+':'
        if not isinstance(event['execution_arn'],str) or not event['execution_arn'].startswith(expected) or ':' in event['execution_arn'][len(expected):]:raise ContractError('Execution is outside approved workflow.')
        state=states.describe_execution(executionArn=event['execution_arn'])
        if state['stateMachineArn']!=approved_machine:raise ContractError('Execution machine identity differs.')
        events=[];page={}
        while True:
            response=states.get_execution_history(executionArn=event['execution_arn'],maxResults=1000,includeExecutionData=True,**page);events+=response['events']
            if len(events)>10000:raise ContractError('Execution history exceeds the bounded limit.')
            if not response.get('nextToken'):break
            page={'nextToken':response['nextToken']}
        failures=[]
        for row in events:
            if row['type']=='LambdaFunctionSucceeded':
                output=json.loads(row['lambdaFunctionSucceededEventDetails']['output'])
                if isinstance(output,dict) and output.get('state')=='failed':failures.append({'event_id':row['id'],'application_failed':True})
        terminal=state['status'] in ('FAILED','TIMED_OUT','ABORTED')
        events=json.loads(json.dumps(events,default=lambda value:value.isoformat()))
        evidence={'execution_arn':event['execution_arn'],'execution_status':state['status'],'history_sha256':digest(encode(events)),'application_failures':failures}
        records=[]
        if state['status']=='RUNNING':return dict(STATUS,state='pending',pipeline_status='RUNNING',application_failure_count=len(failures),alerts=[])
        if terminal or failures:records.append(alert(store,evidence,'application_failure' if failures else 'orchestration_failure','critical','Inspect immutable stage receipts and execution history; acknowledge and investigate; do not restart capture or retrain automatically.',simulated=simulated))
        result=dict(STATUS,state='pending' if state['status']=='RUNNING' else 'completed',pipeline_status=state['status'],application_failure_count=len(failures),alerts=records,operational_forecast_approved=False)
        if result['state']=='pending':return result
        # A deliberate later redrive is a new observation, not permission to overwrite old evidence.
        base=store.prefix+'/monitoring/executions/'+digest(encode({'execution_arn':event['execution_arn'],'history_sha256':evidence['history_sha256']}))
        old=completion(store,base)
        artifacts={'evidence.json':encode(evidence),'result.json':encode(result)}
        if old is not None:
            if old!=dict(result,artifact_sha256={base+'/'+n:digest(v) for n,v in artifacts.items()}):raise ContractError('Completed execution monitoring conflict.')
            return old
        return publish(store,base,artifacts,result)
    except Exception as exc:
        return dict(STATUS,state='failed',stage='execution_monitoring',error_type=type(exc).__name__,message='Execution monitoring stopped; private evidence preserved.')


TERMINAL=('SUCCEEDED','FAILED','TIMED_OUT','ABORTED')


def report_request(store, run_token, execution, model_reference):
    """The explicit report request for one finished weekly run; no outcomes, so performance stays pending."""
    contract.token(run_token)
    summary=store._get(store.prefix+'/weekly/runs/'+digest(run_token.encode())+'/complete.json')
    as_of=games._utc_timestamp(execution['stopDate'].isoformat())
    start=games._utc_timestamp((execution['stopDate']-timedelta(days=7)).isoformat())
    token='monitor-'+run_token if len(run_token)<=56 else 'monitor-'+digest(run_token.encode())[:32]
    return {'operation':'report','schema_version':1,'run_token':token,
            'weekly_reference':{'run_token_sha256':digest(run_token.encode()),'summary_sha256':digest(summary)},
            'model_reference':model_reference,'outcome_sources':[],'as_of':as_of,'windows':[{'start':start,'end':as_of}],
            'review_reference':None,'allow_retrospective_demo':True,'evidence_mode':'saved_retrospective'}


def after_run(execution_arn, store, states, machine, model_reference, send, reviewed='[]'):
    """Run after every finished weekly execution: execution check always, the report when it succeeded.

    Warning and critical alerts go to send(run_token, reference), except a report warning that an approved,
    unexpired review covers (see reviewed_warnings): its notice is 'suppressed' with the review ID. Execution
    failures and monitoring failures are never suppressed. Nothing here retrains or approves anything.
    """
    execution=execution_run({'operation':'execution','schema_version':1,'execution_arn':execution_arn},store,states,machine)
    if execution['state']!='completed':raise ContractError('Execution monitoring did not complete.')
    detail=states.describe_execution(executionArn=execution_arn)
    try:run_token=json.loads(detail['input'])['run_token'];contract.token(run_token)
    except (KeyError,TypeError,ValueError):raise ContractError('Finished execution has no valid run token.') from None
    references=list(execution['alerts']);report=None
    if execution['pipeline_status']=='SUCCEEDED' and not execution['application_failure_count']:
        report=report_run(report_request(store,run_token,detail,model_reference),store,reviewed)
        references+=report.get('alert_references',[])
        if 'alert_reference' in report:references.append(report['alert_reference'])
        elif report['state']=='failed':raise ContractError('Monitoring report failed before recording an alert.')
    notices=[]
    for r in references:
        notice={'alert_id':r['alert_id'],'code':r['code'],'severity':r['severity']}
        if r.get('notice')=='suppressed':notice.update(notice='suppressed',review_id=r['review_id'])
        else:notice['notice']=send(run_token,r)
        notices.append(notice)
    return dict(STATUS,state='completed',run_token=run_token,pipeline_status=execution['pipeline_status'],
                report_state=None if report is None else report['state'],
                report_sha256=None if report is None else report.get('report_sha256'),
                notices=notices,operational_forecast_approved=False)


def handler(event,context):
    try:
        machine=os.environ['WEEKLY_STATE_MACHINE_ARN']
        if isinstance(event,dict) and event.get('source')=='aws.states':
            detail=event['detail']
            if event.get('detail-type')!='Step Functions Execution Status Change' or detail['stateMachineArn']!=machine or detail['status'] not in TERMINAL:raise ContractError('Unexpected workflow event.')
            model=json.loads(os.environ['APPROVED_MODEL_REFERENCE']);topic=os.environ['ALERT_TOPIC_ARN']
            store=MonitorStore(boto3.client('s3',config=CONFIG),os.environ['FBS_S3_BUCKET'],os.environ['FBS_S3_PREFIX'])
            sns=boto3.client('sns',config=CONFIG);private=(store.bucket,store.prefix)
            def send(run_token,reference):return alert_notice.notify(store,sns,topic,run_token,reference,private)
            return after_run(detail['executionArn'],store,boto3.client('stepfunctions',config=CONFIG),machine,model,send,
                             os.environ.get('REVIEWED_WARNINGS','[]'))
        if event.get('operation')=='simulate_alert':
            if os.environ.get('ALLOW_ALERT_SIMULATION','false')!='true' or set(event)!={'operation','schema_version','simulation_token','as_of'} or type(event['schema_version']) is not int or event['schema_version']!=1:
                raise ContractError('Alert simulation is disabled or malformed.')
            contract.token(event['simulation_token']);games._utc_timestamp(event['as_of'])
        elif event.get('operation')=='report':
            request=contract.validate_report(event)
            if request['evidence_mode']=='synthetic_test' and os.environ.get('ALLOW_SYNTHETIC_MONITORING','false')!='true':raise ContractError('Synthetic evidence is disabled in this deployment.')
            if request['model_reference']!=json.loads(os.environ['APPROVED_MODEL_REFERENCE']):raise ContractError('Monitoring model differs from deployment approval.')
        elif event.get('operation')!='execution':raise ContractError('Unknown monitoring operation.')
        store=MonitorStore(boto3.client('s3',config=CONFIG),os.environ['FBS_S3_BUCKET'],os.environ['FBS_S3_PREFIX'])
        if event['operation']=='simulate_alert':
            store._private_bucket()
            reference=alert(store,{'simulation_token_sha256':digest(event['simulation_token'].encode()),'as_of':games._utc_timestamp(event['as_of'])},
                'simulated_monitoring_check','info','Explicit smoke-test alert; not a genuine incident disposition.',simulated=True)
            return dict(STATUS,state='completed',alert_reference=reference,simulated=True)
        result=report_run(event,store,os.environ.get('REVIEWED_WARNINGS','[]')) if event['operation']=='report' else execution_run(event,store,boto3.client('stepfunctions',config=CONFIG),machine)
        if result['state']=='failed':raise ContractError('Monitoring failed; inspect immutable alert/evidence records.')
        return result
    except Exception as exc:
        raise RuntimeError('Monitoring failed or request/configuration rejected; inspect private evidence.') from None
