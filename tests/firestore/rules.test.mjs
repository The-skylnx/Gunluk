import { readFile } from 'node:fs/promises';
import { after, test } from 'node:test';
import { assertFails, assertSucceeds, initializeTestEnvironment } from '@firebase/rules-unit-testing';
import { collection, deleteDoc, doc, getDoc, getDocs, setDoc, setLogLevel, updateDoc } from 'firebase/firestore';

if (process.env.FIRESTORE_EMULATOR_HOST !== '127.0.0.1:8787') {
  throw new Error('Yalnızca yerel Firestore emülatörü ile çalıştırılabilir.');
}

setLogLevel('silent');
const env = await initializeTestEnvironment({
  projectId: 'demo-gunluk',
  firestore: {
    host: '127.0.0.1',
    port: 8787,
    rules: await readFile(new URL('../../firestore.rules', import.meta.url), 'utf8')
  }
});
after(() => env.cleanup());

const own = env.authenticatedContext('writer').firestore();
const another = env.authenticatedContext('reader').firestore();
const guest = env.unauthenticatedContext().firestore();
const journal = db => doc(db, 'users', 'writer');
const sample = {schemaVersion:6, updatedAt:100, habits:[], logs:[{text:'Deneme'}], xp:12, level:1};
await env.withSecurityRulesDisabled(ctx => setDoc(journal(ctx.firestore()), sample));

test('Yalnızca kendi belgesini oluşturur, okur ve günceller', async () => {
  await assertSucceeds(setDoc(doc(another, 'users', 'reader'), sample));
  await assertSucceeds(getDoc(journal(own)));
  await assertSucceeds(updateDoc(journal(own), {updatedAt:101, xp:14}));
  await assertSucceeds(setDoc(journal(own), {...sample, updatedAt:102, logs:[], xp:0}));
});

test('Oturumsuz ve farklı hesaplı istemci günlüğe erişemez', async () => {
  for (const db of [guest, another]) {
    await assertFails(getDoc(journal(db)));
    await assertFails(setDoc(journal(db), {...sample, updatedAt:104}));
    await assertFails(setDoc(doc(db, 'users', 'other'), sample));
  }
  await assertFails(getDocs(collection(own, 'users')));
  await assertFails(deleteDoc(journal(own)));
});

test('Eski kayıt, kimlik alanı ve bozuk belge reddedilir', async () => {
  for (const patch of [{updatedAt:1}, {state:sample}, {level:0}, {logs:42},
    {geminiApiKey:'test'}, {localOwner:'writer'}]) {
    await assertFails(updateDoc(journal(own), {updatedAt:103, ...patch}));
  }
});
