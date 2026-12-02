#!/usr/bin/python
# -*- coding: utf-8 -*-
# Copyright: (c) 2026, Community
# GNU General Public License v3.0+ (see COPYING or https://www.gnu.org/licenses/gpl-3.0.txt)

"""Ansible module for listing the models an agent-network provider credential can reach."""

from __future__ import absolute_import, division, print_function
__metaclass__ = type

DOCUMENTATION = r'''
---
module: netbird_an_model_info
short_description: List the models an agent-network provider credential can reach
description:
  - Ask NetBird which models a provider credential can use
    (C(/api/agent-network/catalog/providers/models)). NetBird queries the
    vendor and returns its answer together with the default prices NetBird
    knows for each model.
  - The credential is either O(api_key), for a provider that is not saved
    yet, or the one stored on an existing provider named by O(provider_id).
  - Use the result to fill O(community.ansible_netbird.netbird_an_provider#module:models).
  - Only some catalog providers can be listed. For the others the API
    answers 422 and the task fails. Take the models from the catalog
    instead, with M(community.ansible_netbird.netbird_info) and
    C(resource=an_catalog_providers).
  - The task also fails when the vendor rejects the credential or cannot
    be reached.
  - The lookup changes nothing in NetBird.
version_added: "1.6.0"
author:
  - NetBird (@netbirdio)
options:
  catalog_provider_id:
    description:
      - Catalog provider to query (for example C(openai_api),
        C(anthropic_api) or C(bedrock_api)).
      - It decides which vendor endpoint is asked and how the credential
        is sent.
    type: str
    required: true
  provider_id:
    description:
      - Existing agent-network provider whose stored credential is used.
      - Its upstream URL is used too, unless O(upstream_url) is given.
      - Mutually exclusive with O(api_key).
    type: str
  api_key:
    description:
      - Credential to query the vendor with, for a provider that is not
        saved yet.
      - Mutually exclusive with O(provider_id).
    type: str
  upstream_url:
    description:
      - Upstream URL of the provider, with scheme.
      - Needed with O(api_key) for vendors that serve their model list from
        the upstream host or whose host names a region.
      - With O(provider_id) it replaces the stored upstream URL for this
        lookup only.
    type: str
extends_documentation_fragment:
  - community.ansible_netbird.netbird
attributes:
  check_mode:
    description: Can run in C(check_mode) and return the same result, because the lookup changes nothing.
    support: full
  diff_mode:
    description: This module changes nothing, so it reports no diff.
    support: none
requirements:
  - python >= 3.9
'''

EXAMPLES = r'''
- name: List the models a new OpenAI key can reach
  community.ansible_netbird.netbird_an_model_info:
    api_url: "https://netbird.example.com"
    api_token: "{{ netbird_token }}"
    catalog_provider_id: openai_api
    api_key: "{{ openai_api_key }}"
    upstream_url: "https://api.openai.com/v1"
  register: reachable

- name: List the models an existing provider can reach
  community.ansible_netbird.netbird_an_model_info:
    api_url: "https://netbird.example.com"
    api_token: "{{ netbird_token }}"
    catalog_provider_id: bedrock_api
    provider_id: "{{ bedrock_provider.provider.id }}"
  register: reachable

- name: Set the models of that existing provider to the ones NetBird can price
  community.ansible_netbird.netbird_an_provider:
    api_url: "https://netbird.example.com"
    api_token: "{{ netbird_token }}"
    provider_id: "{{ bedrock_provider.provider.id }}"
    models: >-
      {{ reachable.models | selectattr('pricing_known')
         | map('dict2items')
         | map('selectattr', 'key', 'in', ['id', 'input_per_1k', 'output_per_1k'])
         | map('items2dict') | list }}
    state: present
'''

RETURN = r'''
models:
  description:
    - The models the credential can reach, in the order the vendor
      returned them.
  returned: success
  type: list
  elements: dict
  contains:
    id:
      description: Identifier to register on the provider.
      type: str
      sample: gpt-5.4
    label:
      description: Display name, where the vendor supplies one.
      type: str
      sample: GPT-5.4
    pricing_known:
      description:
        - Whether NetBird knows a price for the model.
        - When false the prices are all zero and must be set by hand, or
          requests to the model are recorded at no cost.
      type: bool
    input_per_1k:
      description: Default input token price per 1000 tokens, in USD.
      type: float
    output_per_1k:
      description: Default output token price per 1000 tokens, in USD.
      type: float
    cached_input_per_1k:
      description: Default price per 1000 cached prompt tokens, in USD. Absent when the model has none.
      type: float
    cache_read_per_1k:
      description: Default price per 1000 cache read tokens, in USD. Absent when the model has none.
      type: float
    cache_creation_per_1k:
      description: Default price per 1000 cache creation tokens, in USD. Absent when the model has none.
      type: float
count:
  description: Number of models returned.
  returned: success
  type: int
'''

from ansible.module_utils.basic import AnsibleModule
from ansible_collections.community.ansible_netbird.plugins.module_utils.netbird_api import (
    NetBirdAPI,
    NetBirdAPIError,
    netbird_argument_spec
)


def run_module():
    """Main module execution."""
    argument_spec = netbird_argument_spec()
    argument_spec.update(
        catalog_provider_id=dict(type='str', required=True),
        provider_id=dict(type='str'),
        api_key=dict(type='str', no_log=True),
        upstream_url=dict(type='str'),
    )

    module = AnsibleModule(
        argument_spec=argument_spec,
        mutually_exclusive=[('provider_id', 'api_key')],
        required_one_of=[('provider_id', 'api_key')],
        supports_check_mode=True,
    )

    api = NetBirdAPI(
        module,
        module.params['api_url'],
        module.params['api_token'],
        module.params['validate_certs'],
        timeout=module.params['timeout']
    )

    request = {'catalog_provider_id': module.params['catalog_provider_id']}
    for option in ('provider_id', 'api_key', 'upstream_url'):
        if module.params.get(option) is not None:
            request[option] = module.params[option]

    try:
        answer, _unused = api.discover_an_provider_models(request)
    except NetBirdAPIError as e:
        msg = str(e)
        if e.status_code == 422 and 'model-discovery endpoint' in msg:
            msg += (". Take the models from the catalog instead "
                    "(netbird_info with resource=an_catalog_providers)")
        module.fail_json(msg=msg, status_code=e.status_code, response=e.response)

    models = (answer or {}).get('models') or []
    module.exit_json(changed=False, models=models, count=len(models))


def main():
    run_module()


if __name__ == '__main__':
    main()
