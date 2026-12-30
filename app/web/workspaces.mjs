// These identifiers select intentionally public demos, never private customers.
export const WORKSPACES = {
  northstar:{name:'Northstar Gear',initial:'N',question:'How do I return unworn shoes?',
    questions:['How do I return unworn shoes?','What is the process for returning shoes I have not worn?','Can I return shoes worn outside?','Can I return shoes after 30 days?','How do I reset my password?','I received the wrong shoe size. What should I do?','My shoes arrived damaged. What should I do?','How long does a refund take?']},
  harbor:{name:'Harbor Outfitters',initial:'H',question:'What is your return policy?',questions:['What is your return policy?','How do I return unworn shoes?','Can I return shoes after 14 days?','I received the wrong shoe size. What should I do?','My shoes arrived damaged. What should I do?','What is your exchange window?','How long does a refund take?']},
};

export function workspaceProfile(company) {
  if (!Object.hasOwn(WORKSPACES,company)) throw new Error('Unknown public workspace');
  return WORKSPACES[company];
}

export function createCompanyHistory() {
  const buckets=new Map();
  return {
    records(company) {
      workspaceProfile(company);
      if (!buckets.has(company)) buckets.set(company,[]);
      return buckets.get(company);
    },
    add(company,record) {
      if (record.company !== company) throw new Error('History company does not match the request');
      const rows=this.records(company);
      rows.unshift(record); if (rows.length > 200) rows.length=200;
    },
    clear(company) { workspaceProfile(company); buckets.delete(company); },
    clearAll() { buckets.clear(); },
  };
}
