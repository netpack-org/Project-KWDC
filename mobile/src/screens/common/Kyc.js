import React, { useEffect, useState } from 'react';
import { Alert, View } from 'react-native';
import { get, post } from '../../api/client';
import { useApp } from '../../context';
import { Badge, Banner, Button, Card, Field, H2, Loading, Muted, Screen } from '../../ui/kit';
import { PhotoField } from '../../ui/photo';

// What each account type must send. kind: text | photo. opt: optional.
const FORMS = {
  property_owner: [
    { key: 'citizenship_number', label: 'Citizenship certificate number', kind: 'text' },
    { key: 'citizenship_front_url', label: 'Citizenship — front side', kind: 'photo' },
    { key: 'citizenship_back_url', label: 'Citizenship — back side', kind: 'photo' },
    { key: 'bank_name', label: 'Bank name', kind: 'text' },
    { key: 'bank_account_name', label: 'Account holder name', kind: 'text' },
    { key: 'bank_account_number', label: 'Account number', kind: 'text', keyboardType: 'number-pad' },
    { key: 'bank_branch', label: 'Branch', kind: 'text' },
    { key: 'bank_proof_doc_url', label: 'Cheque / bank statement photo', kind: 'photo' },
    { key: 'owner_pan_number', label: 'PAN number', kind: 'text', opt: true },
    { key: 'owner_pan_doc_url', label: 'PAN card photo', kind: 'photo', opt: true },
  ],
  commercial_client: [
    { key: 'company_reg_number', label: 'Company registration number', kind: 'text', opt: true },
    { key: 'company_pan_vat', label: 'Company PAN / VAT number', kind: 'text' },
    { key: 'authorized_signatory_name', label: 'Authorised signatory (full name)', kind: 'text' },
    { key: 'company_reg_doc_url', label: 'Registration certificate', kind: 'photo', opt: true },
    { key: 'company_pan_doc_url', label: 'PAN / VAT certificate', kind: 'photo', opt: true },
  ],
  fleet_partner: [
    { key: 'fleet_operator_pan_vat', label: 'PAN / VAT number', kind: 'text' },
    { key: 'fleet_operator_reg_no', label: 'Transport registration number', kind: 'text', opt: true },
    { key: 'fleet_operator_doc_url', label: 'Registration / PAN document', kind: 'photo' },
  ],
  equipment_owner: [
    { key: 'pan_vat_number', label: 'PAN / VAT number', kind: 'text' },
    { key: 'document_url', label: 'Citizenship or company registration', kind: 'photo' },
  ],
};

// Every account type gives a mobile number first.
const PHONE = { key: 'contact_phone', label: 'Mobile number', kind: 'text', keyboardType: 'phone-pad' };

export default function Kyc() {
  const { session, updateUser, pop } = useApp();
  const role = session.user.user_role;
  const fields = [PHONE, ...(FORMS[role] || FORMS.commercial_client)];
  const [vals, setVals] = useState({});
  const [info, setInfo] = useState(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    get('/api/auth/kyc-profile').then((d) => {
      setInfo(d);
      const p = d.profile || {};
      const init = { profile_photo_url: d.profile_photo_url || '' };
      fields.forEach((f) => { init[f.key] = p[f.key] || (f.key === 'pan_vat_number' ? p.company_pan_vat || '' : '') || ''; });
      init.contact_phone = d.contact_phone || session.user.phone_number || '';
      setVals(init);
    }).catch((e) => setInfo({ error: e.message }));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const set = (k) => (v) => setVals((cur) => ({ ...cur, [k]: v }));

  async function submit() {
    const missing = fields.filter((f) => !f.opt && !String(vals[f.key] || '').trim()).map((f) => f.label);
    if (missing.length) {
      Alert.alert('Please complete', missing.join('\n'));
      return;
    }
    if (!/^(\+?977)?9\d{9}$/.test(vals.contact_phone.replace(/[\s-]/g, ''))) {
      Alert.alert('Mobile number', 'Enter a 10-digit mobile number that starts with 9.');
      return;
    }
    setBusy(true);
    try {
      const body = {};
      fields.forEach((f) => { const v = String(vals[f.key] || '').trim(); if (v || f.opt) body[f.key] = v; });
      body.profile_photo_url = String(vals.profile_photo_url || '').trim();
      const d = await post('/api/auth/submit-kyc', body);
      await updateUser({ kyc_status: 'UNDER_REVIEW', profile_photo_url: body.profile_photo_url || null });
      Alert.alert('Submitted', d.message || 'KTM-WDC will review your documents.');
      pop();
    } catch (e) {
      Alert.alert('Could not submit', e.message);
    } finally {
      setBusy(false);
    }
  }

  if (!info) return <Screen><Loading /></Screen>;
  if (info.error) return <Screen><Banner kind="error">{info.error}</Banner></Screen>;
  const p = info.profile || {};
  const resub = p.resubmission_fields || [];

  return (
    <Screen>
      <View style={{ flexDirection: 'row', justifyContent: 'space-between', alignItems: 'center', marginBottom: 10 }}>
        <H2 style={{ marginBottom: 0 }}>Status</H2>
        <Badge text={info.kyc_status} />
      </View>
      {info.kyc_status === 'VERIFIED' && <Banner kind="ok">Your KYC is verified. You can update details below if they change.</Banner>}
      {p.admin_review_notes ? <Banner kind="warn">KTM-WDC note: {p.admin_review_notes}</Banner> : null}
      {resub.length ? <Banner kind="warn">Please fix: {resub.join(', ')}</Banner> : null}

      <Card>
        <PhotoField
          label="Your photo (optional)"
          value={vals.profile_photo_url}
          onChange={set('profile_photo_url')}
          category="PROFILE_PHOTO"
          round
          hint="A clear face photo. You can skip this."
        />
      </Card>

      <Card>
        {fields.map((f) => (f.kind === 'photo' ? (
          <PhotoField
            key={f.key}
            label={`${f.label}${f.opt ? ' (optional)' : ' *'}`}
            value={vals[f.key]}
            onChange={set(f.key)}
            category="KYC_DOCUMENT"
          />
        ) : (
          <Field
            key={f.key}
            label={`${f.label}${f.opt ? ' (optional)' : ' *'}`}
            value={vals[f.key] || ''}
            onChangeText={set(f.key)}
            keyboardType={f.keyboardType}
            autoCapitalize="characters"
          />
        )))}
        <Muted style={{ marginBottom: 6 }}>* required. Photos must be clear and readable.</Muted>
        <Button title="Submit KYC" onPress={submit} loading={busy} />
      </Card>
    </Screen>
  );
}
