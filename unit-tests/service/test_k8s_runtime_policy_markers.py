#  _  __
# | |/ /___ ___ _ __  ___ _ _ ®
# | ' </ -_) -_) '_ \/ -_) '_|
# |_|\_\___\___| .__/\___|_|
#              |_|
#
# Keeper Commander
# Copyright 2026 Keeper Security Inc.
# Contact: commander@keepersecurity.com
#

import base64
import os
import tempfile
import unittest
from contextlib import redirect_stdout
from dataclasses import dataclass
from io import StringIO
from typing import Optional
from unittest import mock

import yaml

from keepercommander.service.commands.integrations.runtime_policy import (
    apply_runtime_command_policy,
)
from keepercommander.service.commands.integrations.sailpoint.constants import (
    DOCKER_RECORD_ENV,
    SAILPOINT_RECORD_ENV,
)
from keepercommander.service.commands.integrations.sailpoint_app_setup import (
    SailPointAppSetupCommand,
)
from keepercommander.service.commands.service_docker_setup import (
    ServiceDockerSetupCommand,
)
from keepercommander.service.commands.service_now_app_setup import (
    ServiceNowAppSetupCommand,
    ServiceNowDockerServiceConfig,
    ServiceNowSetupConstants,
)
from keepercommander.service.commands.terraform_app_setup import (
    TerraformAppSetupCommand,
    TerraformSetupConstants,
)
from keepercommander.service.decorators.min_commander_version import (
    TERRAFORM_DOCKER_ENV,
    TERRAFORM_DOCKER_ENV_LEGACY,
)
from keepercommander.service.docker.compose_builder import DockerComposeBuilder
from keepercommander.service.docker.federated_setup import FederatedSetupOptions
from keepercommander.service.docker.kubernetes_builder import (
    KubernetesManifestBuilder,
)
from keepercommander.service.docker.models import (
    DockerLoginMode,
    OidcTokenSource,
    ServiceConfig,
    SetupResult,
)
from keepercommander.service.util.exceptions import ValidationError


@dataclass
class _Args:
    commands: Optional[str]


def _oidc_setup_result(record_uid='docker-rec-synthetic-001'):
    return SetupResult(
        folder_uid='folder-synthetic-001',
        folder_name='synthetic-folder',
        app_uid='app-synthetic-001',
        app_name='synthetic-app',
        record_uid=record_uid,
        b64_config=base64.b64encode(b'{"clientId":"synthetic"}').decode('ascii'),
        login_mode=DockerLoginMode.OIDC,
        oidc_token_source=OidcTokenSource.RUNTIME_MOUNT,
        oidc_token_mount_source='/tmp/synthetic-oidc',
    )


def _federated_options():
    return FederatedSetupOptions(
        token_path='/tmp/synthetic-token.jwt',
        issuer='https://issuer.example.test',
        subject='system:serviceaccount:keeper-test:commander-sa',
        generate_kubernetes_manifest=True,
        kubernetes_namespace='keeper-test',
        kubernetes_service_account='commander-sa',
    )


def _service_config_dict(**overrides):
    cfg = {
        'port': 8900,
        'commands': 'record-add,get',
        'queue_enabled': True,
        'ngrok_enabled': False,
        'ngrok_auth_token': '',
        'ngrok_custom_domain': '',
        'ngrok_public_url': '',
        'cloudflare_enabled': False,
        'cloudflare_tunnel_token': '',
        'cloudflare_custom_domain': '',
        'cloudflare_public_url': '',
        'tailscale_enabled': False,
        'tailscale_auth_key': '',
        'tailscale_advertise_tags': '',
        'tailscale_public_url': '',
        'allowed_ip': '0.0.0.0/0,::/0',
        'denied_ip': '',
        'rate_limit': '',
        'encryption_enabled': False,
        'encryption_key': '',
        'token_expiration': '',
    }
    cfg.update(overrides)
    return cfg


def _literal_env_map(deployment_resource):
    container = deployment_resource['spec']['template']['spec']['containers'][0]
    return {
        item['name']: item['value']
        for item in container['env']
        if 'value' in item
    }


class TestK8sRuntimePolicyMarkers(unittest.TestCase):
    def _run_service_setup_execute(self, cmd, setup_result, service_config):
        params = mock.Mock(server='keepersecurity.com')
        with tempfile.TemporaryDirectory() as work_dir:
            prev_cwd = os.getcwd()
            try:
                os.chdir(work_dir)
                with (
                    mock.patch.object(cmd, '_require_file_based_config'),
                    mock.patch.object(
                        cmd, '_require_commander_config_file',
                        return_value=os.path.join(work_dir, 'config.json'),
                    ),
                    mock.patch.object(
                        cmd, 'collect_login_options',
                        return_value=(DockerLoginMode.OIDC, _federated_options()),
                    ),
                    mock.patch.object(cmd, 'run_setup_steps', return_value=setup_result),
                    mock.patch.object(
                        cmd, 'get_service_configuration', return_value=service_config
                    ),
                    mock.patch.object(cmd, '_move_mounted_oidc_token'),
                    mock.patch(
                        'keepercommander.service.docker.setup_base.utils.get_default_path',
                        return_value=os.path.join(work_dir, '.keeper'),
                    ),
                    redirect_stdout(StringIO()),
                ):
                    cmd.execute(params)
                manifest_path = os.path.join(work_dir, 'commander-k8s.yaml')
                self.assertTrue(os.path.isfile(manifest_path))
                with open(manifest_path, encoding='utf-8') as f:
                    return list(yaml.safe_load_all(f))
            finally:
                os.chdir(prev_cwd)

    def test_terraform_execute_k8s_manifest_retains_marker_and_sanitizes_whoami(self):
        cmd = TerraformAppSetupCommand()
        setup_result = _oidc_setup_result('tf-rec-synthetic-001')
        service_config = ServiceConfig(
            **_service_config_dict(commands=TerraformSetupConstants.SERVICE_COMMANDS)
        )
        with mock.patch.object(
            cmd, '_validate_terraform_commands',
            return_value=TerraformSetupConstants.SERVICE_COMMANDS,
        ):
            resources = self._run_service_setup_execute(cmd, setup_result, service_config)

        deployment = next(r for r in resources if r['kind'] == 'Deployment')
        env = _literal_env_map(deployment)
        self.assertEqual(env.get(TERRAFORM_DOCKER_ENV), 'tf-rec-synthetic-001')

        with mock.patch.dict(os.environ, env, clear=True):
            args = _Args(commands='record-add,whoami')
            apply_runtime_command_policy(args)
        self.assertNotIn('whoami', args.commands.split(','))

    def test_servicenow_execute_k8s_manifest_retains_markers_and_sanitizes_whoami(self):
        cmd = ServiceNowAppSetupCommand()
        setup_result = _oidc_setup_result('snow-rec-synthetic-001')
        service_config = ServiceNowDockerServiceConfig(
            **_service_config_dict(commands=ServiceNowSetupConstants.SERVICE_COMMANDS),
            service_type=ServiceNowSetupConstants.SERVICE_TYPE_WORKFLOW,
        )
        with mock.patch.object(
            cmd, '_validate_service_now_commands',
            return_value=ServiceNowSetupConstants.SERVICE_COMMANDS,
        ):
            resources = self._run_service_setup_execute(cmd, setup_result, service_config)

        deployment = next(r for r in resources if r['kind'] == 'Deployment')
        env = _literal_env_map(deployment)
        self.assertEqual(
            env.get(ServiceNowSetupConstants.SERVICENOW_RECORD_ENV),
            'snow-rec-synthetic-001',
        )
        self.assertEqual(
            env.get(ServiceNowSetupConstants.SERVICENOW_SERVICE_TYPE_ENV),
            ServiceNowSetupConstants.SERVICE_TYPE_WORKFLOW,
        )

        with mock.patch.dict(os.environ, env, clear=True):
            args = _Args(commands='record-add,whoami')
            apply_runtime_command_policy(args)
        self.assertNotIn('whoami', args.commands.split(','))

    def test_sailpoint_execute_k8s_manifest_retains_both_markers_without_sidecar(self):
        cmd = SailPointAppSetupCommand()
        setup_result = _oidc_setup_result('docker-rec-synthetic-001')
        service_config = ServiceConfig(**_service_config_dict(commands=cmd.get_service_commands()))
        params = mock.Mock(server='keepersecurity.com')

        with tempfile.TemporaryDirectory() as work_dir:
            prev_cwd = os.getcwd()
            try:
                os.chdir(work_dir)
                config_path = os.path.join(work_dir, 'config.json')
                with (
                    mock.patch.object(cmd, '_require_file_based_config'),
                    mock.patch.object(
                        cmd, '_require_commander_config_file', return_value=config_path
                    ),
                    mock.patch.object(
                        cmd, 'collect_login_options',
                        return_value=(DockerLoginMode.OIDC, _federated_options()),
                    ),
                    mock.patch.object(
                        cmd, '_run_base_docker_setup',
                        return_value=(setup_result, service_config, config_path),
                    ),
                    mock.patch.object(
                        cmd, '_run_integration_setup',
                        return_value=('sp-rec-synthetic-001', mock.Mock()),
                    ),
                    mock.patch.object(cmd, '_move_mounted_oidc_token'),
                    mock.patch.object(cmd, '_print_success_message'),
                    mock.patch(
                        'keepercommander.service.docker.setup_base.utils.get_default_path',
                        return_value=os.path.join(work_dir, '.keeper'),
                    ),
                    redirect_stdout(StringIO()),
                ):
                    cmd.execute(params)

                manifest_path = os.path.join(work_dir, 'commander-k8s.yaml')
                self.assertTrue(os.path.isfile(manifest_path))
                with open(manifest_path, encoding='utf-8') as f:
                    resources = list(yaml.safe_load_all(f))
            finally:
                os.chdir(prev_cwd)

        names = {(r['kind'], r['metadata']['name']) for r in resources}
        self.assertEqual(
            names,
            {
                ('Deployment', 'commander-sailpoint'),
                ('Service', 'commander-sailpoint'),
            },
        )
        deployment = next(r for r in resources if r['kind'] == 'Deployment')
        env = _literal_env_map(deployment)
        self.assertEqual(env.get(DOCKER_RECORD_ENV), 'docker-rec-synthetic-001')
        self.assertEqual(env.get(SAILPOINT_RECORD_ENV), 'sp-rec-synthetic-001')

        with mock.patch.dict(os.environ, env, clear=True):
            args = _Args(commands='search,download-attachment,ksm')
            apply_runtime_command_policy(args)
        self.assertNotIn('download-attachment', args.commands.split(','))
        self.assertNotIn('ksm', args.commands.split(','))

        built_services = cmd._build_docker_compose_builder(
            setup_result, service_config, 'sp-rec-synthetic-001'
        ).build_dict()['services']
        self.assertEqual(list(built_services.keys()), ['commander-sailpoint'])
        self.assertEqual(
            built_services['commander-sailpoint']['environment'][DOCKER_RECORD_ENV],
            'docker-rec-synthetic-001',
        )
        self.assertEqual(
            built_services['commander-sailpoint']['environment'][SAILPOINT_RECORD_ENV],
            'sp-rec-synthetic-001',
        )

    def test_runtime_policy_fails_closed_on_empty_or_whitespace_markers(self):
        cases = (
            {TERRAFORM_DOCKER_ENV: ''},
            {TERRAFORM_DOCKER_ENV: '   '},
            {TERRAFORM_DOCKER_ENV_LEGACY: ''},
            {ServiceNowSetupConstants.SERVICENOW_RECORD_ENV: ''},
            {ServiceNowSetupConstants.SERVICENOW_RECORD_ENV: '   '},
            {
                ServiceNowSetupConstants.SERVICENOW_RECORD_ENV: 'snow-rec-synthetic-001',
                ServiceNowSetupConstants.SERVICENOW_SERVICE_TYPE_ENV: '',
            },
            {
                ServiceNowSetupConstants.SERVICENOW_RECORD_ENV: 'snow-rec-synthetic-001',
                ServiceNowSetupConstants.SERVICENOW_SERVICE_TYPE_ENV: '   ',
            },
            {SAILPOINT_RECORD_ENV: ''},
            {'SLACK_RECORD': '   '},
        )
        for env in cases:
            with self.subTest(env=env):
                with mock.patch.dict(os.environ, env, clear=True):
                    args = _Args(commands='record-add,whoami')
                    with self.assertRaises(ValidationError):
                        apply_runtime_command_policy(args)

    def test_standalone_generic_service_docker_setup_k8s_still_works(self):
        cmd = ServiceDockerSetupCommand()
        setup_result = _oidc_setup_result('docker-rec-generic-001')
        service_config = ServiceConfig(**_service_config_dict(commands='tree,ls'))
        resources = self._run_service_setup_execute(cmd, setup_result, service_config)

        deployment = next(r for r in resources if r['kind'] == 'Deployment')
        env = _literal_env_map(deployment)
        for marker in (
            TERRAFORM_DOCKER_ENV,
            ServiceNowSetupConstants.SERVICENOW_RECORD_ENV,
            ServiceNowSetupConstants.SERVICENOW_SERVICE_TYPE_ENV,
            SAILPOINT_RECORD_ENV,
        ):
            self.assertNotIn(marker, env)

        with mock.patch.dict(os.environ, env, clear=True):
            args = _Args(commands='tree,whoami')
            apply_runtime_command_policy(args)
        self.assertEqual(args.commands, 'tree,whoami')

    def test_compose_builder_rejects_empty_marker_values(self):
        setup_result = _oidc_setup_result()
        cfg = _service_config_dict()
        for env in (
            {TERRAFORM_DOCKER_ENV: ''},
            {ServiceNowSetupConstants.SERVICENOW_RECORD_ENV: '   '},
            {
                ServiceNowSetupConstants.SERVICENOW_RECORD_ENV: 'snow-rec-001',
                ServiceNowSetupConstants.SERVICENOW_SERVICE_TYPE_ENV: '',
            },
            {SAILPOINT_RECORD_ENV: None},
        ):
            with self.subTest(env=env):
                with self.assertRaises(ValueError):
                    DockerComposeBuilder(
                        setup_result, cfg, commander_environment=env
                    ).build_dict()

    def test_kubernetes_builder_rejects_empty_or_missing_markers(self):
        setup_result = _oidc_setup_result()
        cfg = _service_config_dict()
        base_service = {
            'commander': {
                'image': 'keeper/commander:latest',
                'command': (
                    "service-create -p 8900 -c 'ls' -f json -q y "
                    "--ksm-config placeholder"
                ),
            }
        }
        for env in (
            {TERRAFORM_DOCKER_ENV: ''},
            {
                ServiceNowSetupConstants.SERVICENOW_RECORD_ENV: 'snow-rec-001',
                ServiceNowSetupConstants.SERVICENOW_SERVICE_TYPE_ENV: '  ',
            },
        ):
            with self.subTest(env=env):
                services = {'commander': {**base_service['commander'], 'environment': env}}
                with self.assertRaises(ValueError):
                    KubernetesManifestBuilder(
                        setup_result,
                        cfg,
                        namespace='keeper-test',
                        service_account='commander-sa',
                        audience='https://keepersecurity.com',
                        compose_services=services,
                    ).build()

        with self.assertRaises(ValueError):
            KubernetesManifestBuilder(
                setup_result,
                cfg,
                namespace='keeper-test',
                service_account='commander-sa',
                audience='https://keepersecurity.com',
                compose_services=base_service,
                required_commander_env_keys=(TERRAFORM_DOCKER_ENV,),
            ).build()


if __name__ == '__main__':
    unittest.main()
