import json
import unittest
from io import BytesIO
from unittest.mock import MagicMock, patch

from botocore.exceptions import ClientError

from dingo.config import InputArgs
from dingo.data.dataset.s3 import S3Dataset
from dingo.data.datasource.s3 import S3DataSource


class TestS3DataSource(unittest.TestCase):
    """S3DataSource 单元测试"""

    def setUp(self):
        """设置测试环境"""
        self.mock_s3_client = MagicMock()

        # 基础配置
        self.base_config = {
            "input_path": "s3://test-bucket/test/data.jsonl",
            "dataset": {
                "source": "s3",
                "format": "jsonl",
                "field": {
                    "content": "content"
                },
                "s3_config": {
                    "s3_ak": "test_access_key",
                    "s3_sk": "test_secret_key",
                    "s3_endpoint_url": "https://s3.amazonaws.com",
                    "s3_addressing_style": "path"
                }
            }
        }

    def tearDown(self):
        """清理测试环境"""
        pass

    def set_list_pages(self, pages):
        """配置 list_objects_v2 分页器返回的页面。"""
        paginator = MagicMock()
        paginator.paginate.return_value = iter(pages)
        self.mock_s3_client.get_paginator.return_value = paginator
        return paginator

    def test_init_with_valid_config(self):
        """测试使用有效配置初始化"""
        with patch('dingo.data.datasource.s3.boto3.client', return_value=self.mock_s3_client):
            input_args = InputArgs(**self.base_config)
            datasource = S3DataSource(input_args=input_args)

            self.assertEqual(datasource.path, "test/data.jsonl")
            self.assertEqual(datasource.bucket, "test-bucket")
            self.assertIsNotNone(datasource.client)

    def test_init_requires_full_s3_uri(self):
        """测试 input_path 必须是包含 bucket 的完整 S3 URI"""
        for input_path in ["test/data.jsonl", "s3:///test/data.jsonl"]:
            config = self.base_config.copy()
            config["input_path"] = input_path

            with self.assertRaises(ValueError) as context:
                S3DataSource(input_args=InputArgs(**config))

            self.assertIn("S3 input_path must be a full URI", str(context.exception))

    def test_init_missing_credentials(self):
        """测试缺少 S3 凭证时抛出异常"""
        config = self.base_config.copy()
        config["dataset"]["s3_config"]["s3_ak"] = ""

        input_args = InputArgs(**config)

        with self.assertRaises(RuntimeError) as context:
            S3DataSource(input_args=input_args)

        self.assertIn("S3 param must be set", str(context.exception))

    def test_init_missing_endpoint(self):
        """测试缺少 endpoint 时抛出异常"""
        config = self.base_config.copy()
        config["dataset"]["s3_config"]["s3_endpoint_url"] = ""

        input_args = InputArgs(**config)

        with self.assertRaises(RuntimeError) as context:
            S3DataSource(input_args=input_args)

        self.assertIn("S3 param must be set", str(context.exception))

    def test_get_source_type(self):
        """测试获取数据源类型"""
        self.assertEqual(S3DataSource.get_source_type(), "s3")

    def test_load_single_file_jsonl(self):
        """测试加载单个 JSONL 文件"""
        # Mock S3 响应
        mock_body = MagicMock()
        test_data = [
            '{"content": "第一行数据"}',
            '{"content": "第二行数据"}',
            '{"content": "第三行数据"}'
        ]
        mock_body.iter_lines.return_value = [line.encode('utf-8') for line in test_data]

        mock_response = {"Body": mock_body}
        self.mock_s3_client.get_object.return_value = mock_response

        with patch('dingo.data.datasource.s3.boto3.client', return_value=self.mock_s3_client):
            input_args = InputArgs(**self.base_config)
            datasource = S3DataSource(input_args=input_args)

            # 加载数据
            result = list(datasource.load())

            # 验证结果
            self.assertEqual(len(result), 3)
            self.assertEqual(result[0], '{"content": "第一行数据"}')
            self.assertEqual(result[1], '{"content": "第二行数据"}')
            self.assertEqual(result[2], '{"content": "第三行数据"}')

            # 验证 S3 调用
            self.mock_s3_client.get_object.assert_called_once_with(
                Bucket="test-bucket",
                Key="test/data.jsonl"
            )

    def test_load_directory_multiple_files(self):
        """测试加载目录中的多个文件"""
        config = self.base_config.copy()
        config["input_path"] = "s3://test-bucket/test/data/"  # 以 / 结尾表示目录

        # Mock list_objects 响应
        mock_list_response = {
            "Contents": [
                {"Key": "test/data/file1.jsonl"},
                {"Key": "test/data/file2.JSONL"},
                {"Key": "test/data/notes.txt"},
                {"Key": "test/data/metadata.json"},
            ]
        }
        paginator = self.set_list_pages([mock_list_response])

        # Mock get_object 响应
        def mock_get_object(Bucket, Key):
            mock_body = MagicMock()
            if "file1" in Key:
                mock_body.iter_lines.return_value = [b'{"content": "file1 data"}']
            else:
                mock_body.iter_lines.return_value = [b'{"content": "file2 data"}']
            return {"Body": mock_body}

        self.mock_s3_client.get_object.side_effect = mock_get_object

        with patch('dingo.data.datasource.s3.boto3.client', return_value=self.mock_s3_client):
            input_args = InputArgs(**config)
            datasource = S3DataSource(input_args=input_args)

            # 加载数据
            result = list(datasource.load())

            # 验证结果
            self.assertEqual(len(result), 2)
            self.assertIn('{"content": "file1 data"}', result)
            self.assertIn('{"content": "file2 data"}', result)
            loaded_keys = {
                call.kwargs["Key"]
                for call in self.mock_s3_client.get_object.call_args_list
            }
            self.assertEqual(
                loaded_keys,
                {"test/data/file1.jsonl", "test/data/file2.JSONL"},
            )

            # 验证 S3 调用
            self.mock_s3_client.get_paginator.assert_called_once_with(
                "list_objects_v2"
            )
            paginator.paginate.assert_called_once_with(
                Bucket="test-bucket",
                Prefix="test/data/"
            )

    def test_load_ms_swift_directory_skips_non_jsonl_objects(self):
        """ms-swift 前缀读取只加载 .jsonl 对象。"""
        config = json.loads(json.dumps(self.base_config))
        config["input_path"] = "s3://test-bucket/test/traces/"
        config["dataset"]["format"] = "ms_swift"
        self.set_list_pages([{
            "Contents": [
                {"Key": "test/traces/trace.jsonl"},
                {"Key": "test/traces/readme.txt"},
            ]
        }])
        mock_body = MagicMock()
        mock_body.iter_lines.return_value = [
            b'{"messages": [], "trajectory_id": "trace-001"}'
        ]
        self.mock_s3_client.get_object.return_value = {"Body": mock_body}

        with patch('dingo.data.datasource.s3.boto3.client', return_value=self.mock_s3_client):
            datasource = S3DataSource(input_args=InputArgs(**config))
            result = list(datasource.load())

        self.assertEqual(
            result,
            ['{"messages": [], "trajectory_id": "trace-001"}'],
        )
        self.mock_s3_client.get_object.assert_called_once_with(
            Bucket="test-bucket",
            Key="test/traces/trace.jsonl",
        )

    def test_load_directory_reads_all_pages_lazily(self):
        """前缀读取遍历全部页面，并且一次只打开一个对象。"""
        config = json.loads(json.dumps(self.base_config))
        config["input_path"] = "s3://test-bucket/test/data/"
        self.set_list_pages([
            {"Contents": [{"Key": "test/data/file1.jsonl"}]},
            {"Contents": [{"Key": "test/data/file2.jsonl"}]},
        ])

        bodies = []

        def mock_get_object(Bucket, Key):
            body = MagicMock()
            body.iter_lines.return_value = [Key.encode("utf-8")]
            bodies.append(body)
            return {"Body": body}

        self.mock_s3_client.get_object.side_effect = mock_get_object

        with patch('dingo.data.datasource.s3.boto3.client', return_value=self.mock_s3_client):
            datasource = S3DataSource(input_args=InputArgs(**config))
            result = datasource.load()

            self.assertEqual(next(result), "test/data/file1.jsonl")
            self.assertEqual(self.mock_s3_client.get_object.call_count, 1)
            self.assertFalse(bodies[0].close.called)

            self.assertEqual(next(result), "test/data/file2.jsonl")
            self.assertEqual(self.mock_s3_client.get_object.call_count, 2)
            bodies[0].close.assert_called_once_with()

            with self.assertRaises(StopIteration):
                next(result)
            bodies[1].close.assert_called_once_with()

    def test_load_empty_directory(self):
        """空前缀正常返回空结果。"""
        config = json.loads(json.dumps(self.base_config))
        config["input_path"] = "s3://test-bucket/test/empty/"
        self.set_list_pages([{}])

        with patch('dingo.data.datasource.s3.boto3.client', return_value=self.mock_s3_client):
            datasource = S3DataSource(input_args=InputArgs(**config))
            self.assertEqual(list(datasource.load()), [])

        self.mock_s3_client.get_object.assert_not_called()

    def test_load_closes_body_when_consumer_stops(self):
        """调用方提前关闭生成器时释放当前 StreamingBody。"""
        mock_body = MagicMock()
        mock_body.iter_lines.return_value = iter([b"first", b"second"])
        self.mock_s3_client.get_object.return_value = {"Body": mock_body}

        with patch('dingo.data.datasource.s3.boto3.client', return_value=self.mock_s3_client):
            datasource = S3DataSource(input_args=InputArgs(**self.base_config))
            result = datasource.load()
            self.assertEqual(next(result), "first")
            result.close()

        mock_body.close.assert_called_once_with()

    def test_load_empty_file(self):
        """测试加载空文件"""
        # Mock 空文件响应
        mock_body = MagicMock()
        mock_body.iter_lines.return_value = []
        mock_response = {"Body": mock_body}
        self.mock_s3_client.get_object.return_value = mock_response

        with patch('dingo.data.datasource.s3.boto3.client', return_value=self.mock_s3_client):
            input_args = InputArgs(**self.base_config)
            datasource = S3DataSource(input_args=input_args)

            result = list(datasource.load())
            self.assertEqual(len(result), 0)

    def test_load_plaintext_format(self):
        """测试加载 plaintext 格式"""
        config = self.base_config.copy()
        config["dataset"]["format"] = "plaintext"

        # Mock S3 响应
        mock_body = MagicMock()
        test_data = ["第一行文本", "第二行文本", "第三行文本"]
        mock_body.iter_lines.return_value = [line.encode('utf-8') for line in test_data]
        mock_response = {"Body": mock_body}
        self.mock_s3_client.get_object.return_value = mock_response

        with patch('dingo.data.datasource.s3.boto3.client', return_value=self.mock_s3_client):
            input_args = InputArgs(**config)
            datasource = S3DataSource(input_args=input_args)

            result = list(datasource.load())
            self.assertEqual(len(result), 3)
            self.assertEqual(result[0], "第一行文本")

    def test_load_skips_blank_lines_in_json_lines_formats(self):
        """JSON Lines 格式跳过空行，plaintext 保留空行。"""
        lines = [b'{"content": "a"}', b"", b"  ", b'{"content": "b"}']
        records = ['{"content": "a"}', '{"content": "b"}']
        for data_format, expected in [
            ("jsonl", records),
            ("ms_swift", records),
            ("plaintext", ['{"content": "a"}', "", "  ", '{"content": "b"}']),
        ]:
            with self.subTest(data_format=data_format):
                config = json.loads(json.dumps(self.base_config))
                config["dataset"]["format"] = data_format
                mock_body = MagicMock()
                mock_body.iter_lines.return_value = lines
                self.mock_s3_client.get_object.return_value = {"Body": mock_body}
                with patch('dingo.data.datasource.s3.boto3.client', return_value=self.mock_s3_client):
                    datasource = S3DataSource(input_args=InputArgs(**config))
                    self.assertEqual(list(datasource.load()), expected)

    def test_load_ms_swift_format(self):
        """测试从 S3 逐行读取并转换 ms-swift 轨迹"""
        config = json.loads(json.dumps(self.base_config))
        config["dataset"]["format"] = "ms_swift"
        record = {
            "messages": [
                {"role": "user", "content": "检查这条轨迹"},
                {"role": "assistant", "content": "轨迹正常"},
            ],
            "trajectory_id": "trace-001",
        }
        mock_body = MagicMock()
        mock_body.iter_lines.return_value = [
            json.dumps(record, ensure_ascii=False).encode("utf-8")
        ]
        self.mock_s3_client.get_object.return_value = {"Body": mock_body}

        with patch('dingo.data.datasource.s3.boto3.client', return_value=self.mock_s3_client):
            input_args = InputArgs(**config)
            dataset = S3Dataset(source=S3DataSource(input_args=input_args))
            result = list(dataset.get_data())

        self.assertEqual(len(result), 1)
        self.assertEqual(result[0].trajectory_id, "trace-001")
        self.assertEqual(result[0].messages, record["messages"])

    def test_load_unsupported_format_error(self):
        """测试加载不支持的格式时抛出异常"""
        config = self.base_config.copy()
        config["dataset"]["format"] = "json"  # 不支持的格式

        with patch('dingo.data.datasource.s3.boto3.client', return_value=self.mock_s3_client):
            input_args = InputArgs(**config)
            datasource = S3DataSource(input_args=input_args)

            with self.assertRaises(RuntimeError) as context:
                list(datasource.load())

            self.assertIn(
                "S3 format must be one of: jsonl, ms_swift, plaintext",
                str(context.exception),
            )

    def test_to_dict(self):
        """测试转换为字典"""
        with patch('dingo.data.datasource.s3.boto3.client', return_value=self.mock_s3_client):
            input_args = InputArgs(**self.base_config)
            datasource = S3DataSource(input_args=input_args, config_name="test_config")

            result = datasource.to_dict()

            self.assertEqual(result["path"], "s3://test-bucket/test/data.jsonl")
            self.assertEqual(result["config_name"], "test_config")

    def test_different_addressing_styles(self):
        """测试不同的 S3 addressing styles"""
        for style in ["auto", "path", "virtual"]:
            config = self.base_config.copy()
            config["dataset"]["s3_config"]["s3_addressing_style"] = style

            with patch('dingo.data.datasource.s3.boto3.client') as mock_client:
                mock_client.return_value = self.mock_s3_client
                S3DataSource(input_args=InputArgs(**config))

                # 验证 boto3.client 使用了正确的配置
                call_args = mock_client.call_args
                self.assertEqual(
                    call_args[1]['config'].s3['addressing_style'],
                    style
                )

    def test_load_large_file(self):
        """测试加载大文件（多行数据）"""
        # Mock S3 响应 - 1000 行数据
        mock_body = MagicMock()
        test_data = [f'{{"content": "第{i}行数据"}}'.encode('utf-8') for i in range(1000)]
        mock_body.iter_lines.return_value = test_data
        mock_response = {"Body": mock_body}
        self.mock_s3_client.get_object.return_value = mock_response

        with patch('dingo.data.datasource.s3.boto3.client', return_value=self.mock_s3_client):
            input_args = InputArgs(**self.base_config)
            datasource = S3DataSource(input_args=input_args)

            result = list(datasource.load())
            self.assertEqual(len(result), 1000)
            self.assertIn("第0行", result[0])
            self.assertIn("第999行", result[999])


class TestS3DataSourceIntegration(unittest.TestCase):
    """S3DataSource 集成测试（需要真实的 S3 环境或 localstack）"""

    @unittest.skip("需要真实的 S3 环境，跳过集成测试")
    def test_real_s3_connection(self):
        """测试真实的 S3 连接（需要配置真实凭证）"""
        # 这个测试需要真实的 S3 凭证和环境
        # 可以使用 localstack 或 minio 进行本地测试
        pass

    @unittest.skip("需要真实的 S3 环境，跳过集成测试")
    def test_real_s3_data_loading(self):
        """测试真实的 S3 数据加载"""
        pass


if __name__ == "__main__":
    # 运行测试
    unittest.main(verbosity=2)
