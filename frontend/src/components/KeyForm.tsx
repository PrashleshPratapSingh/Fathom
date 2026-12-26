import React, { useState } from 'react';

/** Asks for the access key when the server refuses to answer without one. */
export const KeyForm: React.FC<{ wasRefused: boolean; onSubmit: (key: string) => void }> = ({ wasRefused, onSubmit }) => {
  const [key, setKey] = useState('');
  return (
    <form
      onSubmit={(event) => {
        event.preventDefault();
        onSubmit(key.trim());
      }}
      className="m-auto w-full max-w-md px-5"
    >
      <h1 className="text-headline font-bold">This Fathom server is locked</h1>
      <p className="mt-2">Enter the access key. It is the value of FATHOM_API_KEY on the server.</p>
      <label htmlFor="access-key" className="mb-1 mt-6 block text-small font-semibold">
        Access key
      </label>
      <input
        id="access-key"
        type="password"
        autoComplete="current-password"
        autoFocus
        value={key}
        onChange={(event) => setKey(event.target.value)}
        aria-describedby={wasRefused ? 'access-key-error' : undefined}
        className="field"
      />
      {wasRefused && (
        <p id="access-key-error" role="alert" className="mt-2 text-small font-semibold text-flare-text">
          The server did not accept this key.
        </p>
      )}
      <button type="submit" disabled={!key.trim()} className="btn btn-main mt-4">
        Open Fathom
      </button>
    </form>
  );
};
